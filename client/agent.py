"""
Клиентский агент мониторинга веб-активности.
Сканирует все профили браузеров (Default, Profile 1, Profile 2 и др.) с лимитами чтения.
"""

import argparse
import json
import os
import socket
import sys
import ctypes
import time
import urllib.parse
from datetime import datetime, timedelta

_agent_mutex = None


def ensure_single_instance(mutex_name="WebMonitorAgent_SingleInstance_Mutex"):
    """Не дает запуститься второй копии агента."""
    global _agent_mutex
    kernel32 = ctypes.windll.kernel32
    _agent_mutex = kernel32.CreateMutexW(None, False, mutex_name)
    ERROR_ALREADY_EXISTS = 183

    # Если процесс уже запущен в системе — сразу тихо выходим
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        sys.exit(0)

    return _agent_mutex


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import requests  # noqa: E402

try:
    from client import config  # noqa: E402
    from client.parsers import datetime_to_chromium_time, read_chromium_history  # noqa: E402
except ImportError:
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
            data = json.load(f)
            if isinstance(data, dict):
                return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"last_read": None, "pending": []}


def save_state(state: dict) -> None:
    try:
        with open(config.STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except OSError as exc:
        log(f"[ошибка] не удалось сохранить состояние: {exc}")


# Служебные папки внутри User Data, которые не являются пользовательскими профилями
SKIP_DIRS = {
    "system profile",
    "guest profile",
    "crashpad",
    "shadercache",
    "grshadercache",
    "swreporter",
    "snapshots",
    "pnacl",
    " widevinecdm",
    " crowd Deny",
    "component_crx_cache",
    "extensions_crx_cache",
    " safe browsing",
    "firstpartySetsPreloaded",
    "graphitedawncache",
}


def find_history_files(user_data_dir: str) -> list:
    """
    Ищет файл History во всех профилях внутри User Data
    (Default, Profile 1, Profile 2, кастомные профили и т.д.).
    """
    if not user_data_dir or not os.path.isdir(user_data_dir):
        return []

    # Если в конфиге случайно указали путь сразу до Default, поднимаемся в User Data
    if os.path.basename(os.path.normpath(user_data_dir)).lower() == "default":
        parent_dir = os.path.dirname(os.path.normpath(user_data_dir))
        if os.path.isdir(parent_dir):
            user_data_dir = parent_dir

    found = []
    seen_paths = set()

    # 1. Проверяем прямую папку (на случай нестандартной вложенности)
    direct_history = os.path.join(user_data_dir, config.HISTORY_DB)
    if os.path.isfile(direct_history):
        norm = os.path.normcase(os.path.abspath(direct_history))
        seen_paths.add(norm)
        found.append(("Root", direct_history))

    # 2. Обходим все подпапки первого уровня в User Data
    try:
        for entry in os.scandir(user_data_dir):
            if not entry.is_dir():
                continue
            folder_name = entry.name.strip()
            if folder_name.lower() in SKIP_DIRS:
                continue

            candidate = os.path.join(entry.path, config.HISTORY_DB)
            if os.path.isfile(candidate):
                norm = os.path.normcase(os.path.abspath(candidate))
                if norm not in seen_paths:
                    seen_paths.add(norm)
                    found.append((folder_name, candidate))
    except OSError:
        pass

    return found


def collect_new_logs(last_read_ts) -> tuple:
    now_ts = datetime_to_chromium_time(datetime.now())
    if last_read_ts is None:
        since_ts = datetime_to_chromium_time(datetime.now() - timedelta(hours=24))
    else:
        since_ts = int(last_read_ts)

    browser_roots = getattr(config, "BROWSER_USER_DATA", config.BROWSER_PROFILES)
    logs = []
    max_seen_ts = since_ts
    limit_per_profile = getattr(config, "MAX_READ_PER_PROFILE", 500)

    for browser_name, user_data_dir in browser_roots.items():
        history_files = find_history_files(user_data_dir)
        for profile_name, history_path in history_files:
            try:
                entries = read_chromium_history(
                    history_path, since_ts, limit=limit_per_profile
                )
            except Exception as exc:
                log(f"[предупреждение] ошибка чтения {browser_name} ({profile_name}): {exc}")
                entries = []

            if entries:
                log(f"Найдено {len(entries)} записей в {browser_name} [профиль: {profile_name}]")

            for entry in entries:
                raw_ts = entry.pop("_raw_ts", None)
                if raw_ts and raw_ts > max_seen_ts:
                    max_seen_ts = raw_ts
                entry["browser_name"] = browser_name
                logs.append(entry)

    logs.sort(key=lambda item: item["visited_at"])
    next_ts = max_seen_ts if logs else max(since_ts, now_ts)
    return logs, next_ts


def dedupe(logs: list) -> list:
    seen = set()
    unique = []
    for item in logs:
        url = str(item.get("url", "")).strip()[:500]
        if not url:
            continue
        item["url"] = url
        if item.get("title"):
            item["title"] = str(item["title"]).strip()[:250]
        item.pop("_raw_ts", None)

        key = (item.get("browser_name", "Unknown"), item["url"], item.get("visited_at", ""))
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


DISCOVERY_MAGIC = b"WEBMONITOR_DISCOVER_V1"

_http = requests.Session()
_http.trust_env = False


def discover_server_url(current_url: str, timeout: float = 2.0):
    """
    Ищет сервер WebMonitor в локальной сети по UDP (сначала unicast на прежний IP,
    затем broadcast 255.255.255.255). Возвращает 'http://<ip>:<port>' или None.
    """
    disc_port = getattr(config, "DISCOVERY_PORT", 45888)
    targets = []
    try:
        host = urllib.parse.urlparse(current_url).hostname
        if host and host not in ("localhost", "127.0.0.1"):
            targets.append((host, disc_port))
    except Exception:
        pass
    targets.append(("255.255.255.255", disc_port))
    targets.append(("127.0.0.1", disc_port))

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(timeout)
        for target in targets:
            try:
                sock.sendto(DISCOVERY_MAGIC, target)
            except OSError:
                continue

        deadline = time.time() + timeout
        while time.time() < deadline:
            remaining = max(0.1, deadline - time.time())
            sock.settimeout(remaining)
            try:
                data, addr = sock.recvfrom(1024)
            except socket.timeout:
                break
            except OSError:
                break
            try:
                info = json.loads(data.decode("utf-8", errors="ignore"))
                if info.get("service") == "WebMonitor" and int(info.get("port", 0)) > 0:
                    found_port = int(info["port"])
                    found_ip = addr[0]
                    return f"http://{found_ip}:{found_port}"
            except Exception:
                continue
    finally:
        sock.close()
    return None


def send_batch(payload: dict) -> bool:
    try:
        resp = _http.post(
            f"{config.SERVER_URL}/api/v1/telemetry",
            json=payload,
            timeout=(4, config.REQUEST_TIMEOUT),
        )
        if resp.status_code != 200:
            log(f"Сервер вернул код {resp.status_code}: {resp.text[:200]}")
        return resp.status_code == 200
    except requests.RequestException as exc:
        log(f"Ошибка связи с сервером ({config.SERVER_URL}): {exc}")
        return False


def run_once(state: dict, explicit_url: bool = False) -> None:
    hostname = socket.gethostname()
    ip_address = get_local_ip()

    # Если ранее автопоиск нашёл рабочий адрес и URL не задан явно флагом --server-url — используем его
    if not explicit_url and state.get("discovered_url"):
        config.SERVER_URL = str(state["discovered_url"]).rstrip("/")

    new_logs, new_last_read = collect_new_logs(state.get("last_read"))

    raw_pending = state.get("pending", []) + new_logs
    pending = dedupe(raw_pending)

    if len(pending) > config.MAX_PENDING:
        pending = pending[-config.MAX_PENDING:]

    if not pending:
        state["last_read"] = new_last_read
        log("новых записей нет, отправка пропущена")
        return

    batch_size = getattr(config, "MAX_BATCH_SIZE", 500)
    discovered_tried = False

    while pending:
        batch_to_send = pending[:batch_size]
        remaining_pending = pending[batch_size:]

        payload = {
            "hostname": hostname,
            "ip_address": ip_address,
            "logs": batch_to_send,
        }
        log(f"отправка {len(batch_to_send)} записей (в очереди останется {len(remaining_pending)})...")

        sent = send_batch(payload)
        if not sent and not discovered_tried:
            discovered_tried = True
            found_url = discover_server_url(config.SERVER_URL)
            if found_url:
                log(f"автопоиск: найден сервер WebMonitor -> {found_url}")
                config.SERVER_URL = found_url
                state["discovered_url"] = found_url
                sent = send_batch(payload)

        if sent:
            pending = remaining_pending
            state["pending"] = pending
            state["last_read"] = new_last_read
            state["discovered_url"] = config.SERVER_URL
            log("сервер подтвердил прием")
        else:
            state["pending"] = pending
            log("сервер недоступен, логи сохранены в очереди")
            break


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
    parser.add_argument("--server-url", type=str, default=None, help="URL сервера")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.interval:
        config.SEND_INTERVAL = max(5, args.interval)
    if args.server_url:
        config.SERVER_URL = args.server_url.rstrip("/")
    if args.install:
        install_autostart()
        return
    if args.remove:
        remove_autostart()
        return

    explicit_url = bool(args.server_url)
    log("=" * 50)
    log(f"Агент мониторинга запущен (PID {os.getpid()})")
    log(f"Сервер: {config.SERVER_URL}")
    while True:
        try:
            state = load_state()
            run_once(state, explicit_url=explicit_url)
            save_state(state)
        except Exception as exc:
            log(f"[ошибка цикла] {exc}")
        if args.once:
            break
        time.sleep(config.SEND_INTERVAL)


if __name__ == "__main__":
    if "--install" not in sys.argv and "--remove" not in sys.argv and "--once" not in sys.argv:
        ensure_single_instance()
    main()