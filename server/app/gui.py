"""
Десктоп-приложение преподавателя (Tkinter).

Новые возможности:
    * Окно «⚙ Настройки БД» — подключение к любому PostgreSQL (хост, порт, база, логин, пароль)
      с автоматическим сохранением в %APPDATA%\\web_monitor_db.json и автосозданием базы;
    * Выбор лимита загружаемых записей (100, 300, 500, 1000, 2000), чтобы интерфейс не зависал;
    * Серверный поиск по URL / заголовку страницы;
    * Кнопка «Собрать с этого ПК» для мгновенной проверки работы парсера истории браузеров;
    * Полная защита от повторного запуска окна (Mutex) и чистое уничтожение серверных процессов.
"""

from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import json
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from tkinter import filedialog, messagebox, ttk
import tkinter as tk

import requests
from tkcalendar import DateEntry

try:
    from server.config import (
        CONFIG_FILE,
        load_settings,
        save_settings,
        test_and_ensure_database,
    )
except ImportError:
    from server import config as _sc
    CONFIG_FILE = getattr(
        _sc,
        "CONFIG_FILE",
        os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "web_monitor_db.json")
    )
    load_settings = getattr(_sc, "load_settings", lambda: {})
    save_settings = getattr(_sc, "save_settings", lambda s: s)
    test_and_ensure_database = getattr(_sc, "test_and_ensure_database", lambda s: (True, "OK"))

REFRESH_MS = 30_000
RETRY_SERVER_MS = 8_000

LOG_FILE = os.path.join(
    os.environ.get("APPDATA", os.path.expanduser("~")),
    "web_monitor_gui.log",
)

COLUMNS = ("num", "time", "host", "ip", "browser", "title", "url")
HEADERS = {
    "num": "№",
    "time": "Время",
    "host": "ПК",
    "ip": "IP",
    "browser": "Браузер",
    "title": "Заголовок страницы",
    "url": "URL / Поисковый запрос",
}
WIDTHS = {
    "num": 45,
    "time": 125,
    "host": 130,
    "ip": 110,
    "browser": 120,
    "title": 270,
    "url": 340,
}

ALL_HOSTS = "— Все ПК —"
LIMIT_OPTIONS = ("100", "300", "500", "1000", "2000")

ACCENT = "#2f5496"
SUCCESS = "#2e7d32"
HEADER_BG = "#1f3a68"

DISCOVERY_PORT = int(os.environ.get("MONITOR_DISCOVERY_PORT", "45888"))
DISCOVERY_MAGIC = b"WEBMONITOR_DISCOVER_V1"

_http = requests.Session()
_http.trust_env = False


def get_server_port() -> int:
    cfg = load_settings()
    try:
        return int(cfg.get("server_port", 8000))
    except (TypeError, ValueError):
        return 8000


def get_server_url() -> str:
    return f"http://127.0.0.1:{get_server_port()}"


def get_local_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def get_lan_server_url() -> str:
    return f"http://{get_local_ip()}:{get_server_port()}"


def log(message: str) -> None:
    line = f"[{dt.datetime.now():%d.%m.%Y %H:%M:%S}] {message}"
    try:
        print(line)
    except Exception:
        pass
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _patch_console_streams() -> None:
    class _NullStream:
        def write(self, *args, **kwargs):
            pass

        def flush(self, *args, **kwargs):
            pass

        def isatty(self):
            return False

    if sys.stdout is None:
        sys.stdout = _NullStream()
    if sys.stderr is None:
        sys.stderr = _NullStream()


_patch_console_streams()


# ---------------------------------------------------------------------------
# Управление процессами и блокировками
# ---------------------------------------------------------------------------

_server_subproc: subprocess.Popen | None = None
_teacher_mutex = None


def ensure_teacher_single_instance():
    """Запрещает запуск второго окна преподавателя."""
    global _teacher_mutex
    kernel32 = ctypes.windll.kernel32
    _teacher_mutex = kernel32.CreateMutexW(None, False, "WebMonitorTeacher_SingleInstance_Mutex")
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        ctypes.windll.user32.MessageBoxW(
            0,
            "Панель преподавателя уже запущена!\nПроверьте панель задач или трей.",
            "WebMonitor",
            0x30,
        )
        sys.exit(0)
    return _teacher_mutex


def stop_server_process() -> None:
    """
    Принудительно уничтожает сервер вместе со всеми дочерними процессами Uvicorn (/T)
    и выжидает разблокировку папки _MEI в %TEMP%.
    """
    global _server_subproc
    if _server_subproc is not None:
        pid = _server_subproc.pid
        if os.name == "nt":
            try:
                # /F - принудительно, /T - всё дерево (и загрузчик, и дочерний python)
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            except Exception:
                pass
        else:
            try:
                _server_subproc.kill()
            except Exception:
                pass

        _server_subproc = None
        # Даем Windows время отпустить дескрипторы библиотек во временной папке
        time.sleep(0.4)


def server_health() -> tuple[bool, bool, str]:
    """Возвращает (server_alive, db_connected, detail)."""
    url = get_server_url()
    try:
        resp = _http.get(f"{url}/api/v1/health", timeout=2)
        if resp.status_code == 200:
            return True, True, "OK"
        data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        return True, False, data.get("detail", f"HTTP {resp.status_code}")
    except requests.RequestException as exc:
        return False, False, str(exc)


def start_server_process() -> None:
    global _server_subproc
    stop_server_process()

    if getattr(sys, "frozen", False):
        command = [sys.executable, "--server"]
    else:
        command = [sys.executable, "-m", "server.app.gui", "--server"]

    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        _server_subproc = subprocess.Popen(
            command,
            cwd=os.getcwd(),
            creationflags=flags,
            stdin=None,
            stdout=None,
            stderr=None,
            close_fds=True,
        )
        log(f"запущен серверный процесс (PID {_server_subproc.pid}): {' '.join(command)}")
    except Exception as exc:
        log(f"не удалось запустить серверный процесс: {exc}")


def _start_discovery_responder(server_port: int) -> None:
    """Фоновый UDP-маяк: отвечает агентам текущим портом сервера при смене IP или порта."""
    def _loop():
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", DISCOVERY_PORT))
            log(f"UDP-автопоиск активен на порту {DISCOVERY_PORT} (HTTP-порт: {server_port})")
            reply = json.dumps(
                {
                    "service": "WebMonitor",
                    "port": int(server_port),
                    "hostname": socket.gethostname(),
                }
            ).encode("utf-8")
            while True:
                try:
                    data, addr = sock.recvfrom(512)
                    if data.strip() == DISCOVERY_MAGIC:
                        sock.sendto(reply, addr)
                except OSError:
                    break
        except OSError as exc:
            log(f"UDP-автопоиск недоступен на порту {DISCOVERY_PORT}: {exc}")
        finally:
            try:
                sock.close()
            except Exception:
                pass

    t = threading.Thread(target=_loop, daemon=True)
    t.start()


def run_server_mode() -> None:
    _patch_console_streams()
    import logging

    logging.basicConfig(
        filename=LOG_FILE,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        from server.app.main import app
        import uvicorn

        cfg = load_settings()
        host = str(cfg.get("server_host", "0.0.0.0"))
        port = int(cfg.get("server_port", 8000))
        _start_discovery_responder(port)
        log(f"серверный процесс слушает {host}:{port}")
        uvicorn.run(app, host=host, port=port, log_level="info")
    except Exception:
        log("серверный процесс упал:\n" + traceback.format_exc())


def wait_server(timeout: float = 15.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        alive, _, _ = server_health()
        if alive:
            return True
        time.sleep(0.5)
    return False


# ---------------------------------------------------------------------------
# Диалоговое окно настроек БД
# ---------------------------------------------------------------------------

class DatabaseSettingsDialog(tk.Toplevel):
    """Окно настройки подключения к PostgreSQL с проверкой и сохранением."""

    def __init__(self, parent: tk.Tk, on_saved_callback):
        super().__init__(parent)
        self.on_saved_callback = on_saved_callback
        self.title("Настройки подключения к базе данных PostgreSQL")
        self.geometry("500x390")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        cfg = load_settings()

        self.host_var = tk.StringVar(value=str(cfg.get("db_host", "localhost")))
        self.port_var = tk.StringVar(value=str(cfg.get("db_port", 5432)))
        self.name_var = tk.StringVar(value=str(cfg.get("db_name", "web_monitor")))
        self.user_var = tk.StringVar(value=str(cfg.get("db_user", "postgres")))
        self.pass_var = tk.StringVar(value=str(cfg.get("db_password", "123")))
        self.srv_port_var = tk.StringVar(value=str(cfg.get("server_port", 8000)))
        self.status_var = tk.StringVar(value=f"Файл настроек: {CONFIG_FILE}")

        self._build_ui()

    def _build_ui(self) -> None:
        pad = ttk.Frame(self, padding=18)
        pad.pack(fill="both", expand=True)

        ttk.Label(
            pad,
            text="Параметры подключения к PostgreSQL",
            font=("Segoe UI", 12, "bold"),
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 12))

        fields = [
            ("Хост / IP базы данных:", self.host_var, False),
            ("Порт PostgreSQL (обычно 5432):", self.port_var, False),
            ("Имя базы данных:", self.name_var, False),
            ("Пользователь:", self.user_var, False),
            ("Пароль:", self.pass_var, True),
            ("Порт веб-сервера для локалки (по умолчанию 8000):", self.srv_port_var, False),
        ]

        for idx, (label_text, var, is_password) in enumerate(fields, start=1):
            ttk.Label(pad, text=label_text).grid(row=idx, column=0, sticky="w", pady=5)
            entry = ttk.Entry(
                pad,
                textvariable=var,
                width=32,
                show="*" if is_password else "",
                font=("Segoe UI", 10),
            )
            entry.grid(row=idx, column=1, sticky="ew", padx=(10, 0), pady=5)

        pad.columnconfigure(1, weight=1)

        ttk.Label(
            pad,
            textvariable=self.status_var,
            foreground="#4a5568",
            wraplength=460,
            font=("Segoe UI", 9),
        ).grid(row=7, column=0, columnspan=2, sticky="w", pady=(12, 10))

        btn_frame = ttk.Frame(pad)
        btn_frame.grid(row=8, column=0, columnspan=2, sticky="ew", pady=(8, 0))

        ttk.Button(
            btn_frame,
            text="🔌 Проверить и создать БД",
            style="Secondary.TButton",
            command=self._test_connection,
        ).pack(side="left", padx=(0, 8))

        ttk.Button(
            btn_frame,
            text="💾 Сохранить и подключиться",
            style="Accent.TButton",
            command=self._save_and_apply,
        ).pack(side="right")

    def _collect_dict(self) -> dict | None:
        try:
            db_port = int(self.port_var.get().strip())
            srv_port = int(self.srv_port_var.get().strip())
        except ValueError:
            messagebox.showerror("Ошибка", "Порт должен быть целым числом!", parent=self)
            return None

        if not (1 <= db_port <= 65535) or not (1 <= srv_port <= 65535):
            messagebox.showerror("Ошибка", "Порт должен быть в диапазоне от 1 до 65535!", parent=self)
            return None

        return {
            "db_host": self.host_var.get().strip() or "localhost",
            "db_port": db_port,
            "db_name": self.name_var.get().strip() or "web_monitor",
            "db_user": self.user_var.get().strip() or "postgres",
            "db_password": self.pass_var.get(),
            "server_port": srv_port,
        }

    def _test_connection(self) -> None:
        data = self._collect_dict()
        if not data:
            return
        self.status_var.set("Проверка подключения к PostgreSQL…")
        self.update_idletasks()
        ok, msg = test_and_ensure_database(data)
        self.status_var.set(msg)
        if ok:
            messagebox.showinfo("Успешно", msg, parent=self)
        else:
            messagebox.showerror("Ошибка подключения", msg, parent=self)

    def _save_and_apply(self) -> None:
        data = self._collect_dict()
        if not data:
            return
        ok, msg = test_and_ensure_database(data)
        save_settings(data)
        if not ok:
            if not messagebox.askyesno(
                "Предупреждение",
                f"{msg}\n\nВсё равно сохранить эти настройки?",
                parent=self,
            ):
                return
        self.destroy()
        if self.on_saved_callback:
            self.on_saved_callback()


class ServerPortDialog(tk.Toplevel):
    """Быстрое окно смены порта локального сервера (для подключения учеников по сети)."""

    def __init__(self, parent: tk.Tk, on_saved_callback):
        super().__init__(parent)
        self.on_saved_callback = on_saved_callback
        self.title("Порт сервера для локальной сети")
        self.geometry("460x235")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.local_ip = get_local_ip()
        self.port_var = tk.StringVar(value=str(get_server_port()))
        self.preview_var = tk.StringVar(value=f"Адрес для учеников: http://{self.local_ip}:{get_server_port()}")
        self.port_var.trace_add("write", self._update_preview)

        self._build_ui()

    def _update_preview(self, *_args) -> None:
        raw = self.port_var.get().strip() or "8000"
        self.preview_var.set(f"Адрес для учеников: http://{self.local_ip}:{raw}")

    def _build_ui(self) -> None:
        pad = ttk.Frame(self, padding=18)
        pad.pack(fill="both", expand=True)

        ttk.Label(
            pad,
            text="Настройка порта локальной сети",
            font=("Segoe UI", 12, "bold"),
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))

        ttk.Label(pad, text="Ваш IP в локальной сети:").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Label(pad, text=self.local_ip, font=("Segoe UI", 10, "bold")).grid(
            row=1, column=1, sticky="w", padx=(10, 0), pady=4
        )

        ttk.Label(pad, text="Порт сервера (1–65535):").grid(row=2, column=0, sticky="w", pady=6)
        entry = ttk.Entry(pad, textvariable=self.port_var, width=16, font=("Segoe UI", 10))
        entry.grid(row=2, column=1, sticky="w", padx=(10, 0), pady=6)
        entry.focus_set()
        entry.select_range(0, "end")
        entry.bind("<Return>", lambda _e: self._apply())

        ttk.Label(
            pad,
            textvariable=self.preview_var,
            foreground="#1f3a68",
            font=("Segoe UI", 9, "bold"),
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(10, 12))

        btn_frame = ttk.Frame(pad)
        btn_frame.grid(row=4, column=0, columnspan=2, sticky="ew")

        ttk.Button(
            btn_frame,
            text="Отмена",
            style="Secondary.TButton",
            command=self.destroy,
        ).pack(side="left")

        ttk.Button(
            btn_frame,
            text="💾 Применить порт и перезапустить сервер",
            style="Accent.TButton",
            command=self._apply,
        ).pack(side="right")

    def _apply(self) -> None:
        raw = self.port_var.get().strip()
        try:
            new_port = int(raw)
        except ValueError:
            messagebox.showerror("Ошибка", "Порт должен быть целым числом!", parent=self)
            return
        if not (1 <= new_port <= 65535):
            messagebox.showerror("Ошибка", "Порт должен быть в диапазоне от 1 до 65535!", parent=self)
            return

        save_settings({"server_port": new_port})
        self.destroy()
        if self.on_saved_callback:
            self.on_saved_callback()


# ---------------------------------------------------------------------------
# Главное десктопное окно преподавателя
# ---------------------------------------------------------------------------

class TeacherApp:
    """Главное окно: шапка, фильтры, лимиты, поиск, статистика, таблица, статус-бар."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self._apply_style()

        root.title("Мониторинг веб-активности — панель преподавателя")
        root.geometry("1320x740")
        root.minsize(1060, 560)

        self.date_var = tk.StringVar(value=dt.date.today().isoformat())
        self.host_var = tk.StringVar(value=ALL_HOSTS)
        self.limit_var = tk.StringVar(value="500")
        self.search_var = tk.StringVar(value="")
        self.stats_var = tk.StringVar(value="Загрузка данных…")

        self._build_header()
        self._build_toolbar()
        self._build_stats()
        self._build_table()
        self._build_statusbar()

        self._row_urls = {}
        self.tree.bind("<Control-Button-1>", self._open_url_by_click)

        log("окно приложения открыто")
        self.root.after(200, self.connect)
        self.root.after(REFRESH_MS, self._auto_refresh)
        self.root.after(RETRY_SERVER_MS, self._auto_retry_server)

    def _apply_style(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")

        style.configure("Header.TFrame", background=HEADER_BG)
        style.configure("Title.TLabel", background=HEADER_BG, foreground="#ffffff",
                        font=("Segoe UI", 17, "bold"))
        style.configure("Subtitle.TLabel", background=HEADER_BG, foreground="#c9d6ee",
                        font=("Segoe UI", 9))

        style.configure("Card.TFrame", background="#ffffff")
        style.configure("Toolbar.TFrame", background="#eef2f8")
        style.configure("TLabel", font=("Segoe UI", 10))
        style.configure("Stats.TLabel", background="#ffffff", foreground="#1f2430",
                        font=("Segoe UI", 10, "bold"))

        style.configure("Accent.TButton", background=ACCENT, foreground="#ffffff",
                        font=("Segoe UI", 10, "bold"), padding=(12, 7))
        style.map("Accent.TButton", background=[("active", "#1f3a68")])

        style.configure("Success.TButton", background=SUCCESS, foreground="#ffffff",
                        font=("Segoe UI", 10, "bold"), padding=(12, 7))
        style.map("Success.TButton", background=[("active", "#1b5e20")])

        style.configure("Secondary.TButton", background="#e3e9f2", foreground="#1f2430",
                        font=("Segoe UI", 10), padding=(10, 7))
        style.map("Secondary.TButton", background=[("active", "#cbd8ec")])

        style.configure("Treeview", rowheight=26, background="#ffffff",
                        fieldbackground="#ffffff", font=("Segoe UI", 10))
        style.configure("Treeview.Heading", font=("Segoe UI", 10, "bold"),
                        background="#dce6f5", foreground="#1f3a68")

        style.configure("Status.TLabel", background="#f4f6f9", foreground="#4a5568",
                        font=("Segoe UI", 9), relief="sunken")

    def _build_header(self) -> None:
        header = ttk.Frame(self.root, style="Header.TFrame", padding=(18, 12))
        header.pack(fill="x")
        ttk.Label(header, text="🖥️ Мониторинг веб-активности", style="Title.TLabel").pack(side="left")

        right_box = ttk.Frame(header, style="Header.TFrame")
        right_box.pack(side="right")
        ttk.Button(
            right_box,
            text="⚙ Настройки БД",
            style="Secondary.TButton",
            command=self.open_db_settings,
        ).pack(side="right", padx=(8, 0))
        self.port_btn = ttk.Button(
            right_box,
            text=f"🔌 Порт: {get_server_port()}",
            style="Secondary.TButton",
            command=self.open_port_settings,
        )
        self.port_btn.pack(side="right", padx=(8, 0))
        ttk.Button(
            right_box,
            text="📥 Собрать с этого ПК",
            style="Secondary.TButton",
            command=self.collect_local_now,
        ).pack(side="right", padx=(8, 0))

    def _build_toolbar(self) -> None:
        bar = ttk.Frame(self.root, style="Toolbar.TFrame", padding=(12, 10))
        bar.pack(fill="x")

        ttk.Label(bar, text="Дата:", style="TLabel").pack(side="left")
        self.date_entry = DateEntry(
            bar,
            textvariable=self.date_var,
            width=11,
            date_pattern="yyyy-mm-dd",
            locale="ru_RU",
            font=("Segoe UI", 10),
            background="#ffffff",
            foreground="#1f2430",
            selectbackground=ACCENT,
            selectforeground="#ffffff",
        )
        self.date_entry.pack(side="left", padx=4)
        self.date_entry.bind("<<DateEntrySelected>>", lambda _e: self.refresh())

        ttk.Button(bar, text="Сегодня", style="Secondary.TButton",
                   command=self.set_today).pack(side="left", padx=(0, 10))

        ttk.Label(bar, text="ПК:", style="TLabel").pack(side="left")
        self.host_combo = ttk.Combobox(
            bar, textvariable=self.host_var, state="readonly", width=18, font=("Segoe UI", 10)
        )
        self.host_combo["values"] = [ALL_HOSTS]
        self.host_combo.pack(side="left", padx=(4, 10))
        self.host_combo.bind("<<ComboboxSelected>>", lambda _e: self.refresh())

        ttk.Label(bar, text="Поиск:", style="TLabel").pack(side="left")
        search_entry = ttk.Entry(bar, textvariable=self.search_var, width=20, font=("Segoe UI", 10))
        search_entry.pack(side="left", padx=(4, 10))
        search_entry.bind("<Return>", lambda _e: self.refresh())

        ttk.Label(bar, text="Лимит:", style="TLabel").pack(side="left")
        limit_combo = ttk.Combobox(
            bar,
            textvariable=self.limit_var,
            values=LIMIT_OPTIONS,
            state="readonly",
            width=6,
            font=("Segoe UI", 10),
        )
        limit_combo.pack(side="left", padx=(4, 10))
        limit_combo.bind("<<ComboboxSelected>>", lambda _e: self.refresh())

        ttk.Button(bar, text="⟳ Обновить", style="Accent.TButton",
                   command=self.refresh).pack(side="left", padx=3)
        ttk.Button(bar, text="⬇ В Excel", style="Success.TButton",
                   command=self.export_excel).pack(side="left", padx=3)
        ttk.Button(bar, text="🌐 Браузер", style="Secondary.TButton",
                   command=self.open_browser).pack(side="left", padx=3)

    def _build_stats(self) -> None:
        panel = ttk.Frame(self.root, style="Card.TFrame", padding=(14, 6))
        panel.pack(fill="x")
        ttk.Label(panel, textvariable=self.stats_var, style="Stats.TLabel").pack(side="left")

    def _build_table(self) -> None:
        frame = ttk.Frame(self.root, style="Card.TFrame", padding=(12, 0))
        frame.pack(fill="both", expand=True)

        self.tree = ttk.Treeview(frame, columns=COLUMNS, show="headings", selectmode="browse")
        for col in COLUMNS:
            self.tree.heading(col, text=HEADERS[col])
            anchor = "center" if col == "num" else "w"
            self.tree.column(col, width=WIDTHS[col], anchor=anchor)

        scroll_y = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        scroll_x = ttk.Scrollbar(frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)

        self.tree.tag_configure("odd", background="#f6f9fe")
        self.tree.tag_configure("even", background="#ffffff")

        self.tree.pack(side="left", fill="both", expand=True)
        scroll_y.pack(side="right", fill="y")
        scroll_x.pack(side="bottom", fill="x")

    def _build_statusbar(self) -> None:
        self.status_var = tk.StringVar(value="Проверка подключения к БД и серверу…")
        ttk.Label(self.root, textvariable=self.status_var, style="Status.TLabel",
                  padding=(10, 5)).pack(side="bottom", fill="x")

    # -------------------- Подключение и БД --------------------

    def set_status(self, text: str) -> None:
        self.status_var.set(text)

    def open_db_settings(self) -> None:
        DatabaseSettingsDialog(self.root, on_saved_callback=self._on_db_settings_saved)

    def open_port_settings(self) -> None:
        ServerPortDialog(self.root, on_saved_callback=self._on_db_settings_saved)

    def _update_port_button(self) -> None:
        if hasattr(self, "port_btn"):
            self.port_btn.configure(text=f"🔌 Порт: {get_server_port()}")

    def _on_db_settings_saved(self) -> None:
        self._update_port_button()
        self.set_status(f"Перезапуск сервера на порту {get_server_port()}…")
        self.root.update_idletasks()
        stop_server_process()
        start_server_process()
        wait_server(10.0)
        self.connect()

    def connect(self) -> None:
        cfg = load_settings()
        db_ok, db_msg = test_and_ensure_database(cfg)
        if not db_ok:
            self.set_status(f"Ошибка БД: {db_msg}")
            self.stats_var.set("⚠ Нет подключения к PostgreSQL. Нажмите «⚙ Настройки БД».")
            self.open_db_settings()
            return

        alive, _, _ = server_health()
        if not alive:
            start_server_process()
            wait_server(12.0)

        try:
            _http.post(f"{get_server_url()}/api/v1/reload-db", timeout=3)
        except requests.RequestException:
            pass

        self.load_computers()
        self.refresh()

    def _auto_retry_server(self) -> None:
        alive, _, _ = server_health()
        if not alive:
            start_server_process()
        self.root.after(RETRY_SERVER_MS, self._auto_retry_server)

    # -------------------- Разовый сбор истории с текущего ПК --------------------

    def collect_local_now(self) -> None:
        """Запускает разовый сбор истории с текущего ПК через WebMonitorAgent."""
        try:
            exe_dir = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.getcwd()
            agent_exe = os.path.join(exe_dir, "WebMonitorAgent.exe")

            if not os.path.isfile(agent_exe):
                dist_candidate = os.path.join(exe_dir, "dist", "WebMonitorAgent.exe")
                if os.path.isfile(dist_candidate):
                    agent_exe = dist_candidate

            if os.path.isfile(agent_exe):
                res = subprocess.run(
                    [agent_exe, "--once", "--server-url", get_server_url()],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
            else:
                script_path = os.path.join(os.getcwd(), "client", "agent.py")
                res = subprocess.run(
                    [sys.executable, script_path, "--once", "--server-url", get_server_url()],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )

            time.sleep(1.0)
            self.load_computers()
            self.refresh()
            messagebox.showinfo(
                "Сбор выполнен",
                "История посещений успешно собрана агентом и передана на сервер!",
            )
        except Exception as exc:
            messagebox.showerror("Ошибка сбора", f"Не удалось запустить сбор:\n{exc}")

    # -------------------- Фильтры и данные --------------------

    def _parse_date(self) -> dt.date:
        try:
            return dt.date.fromisoformat(self.date_var.get().strip())
        except ValueError:
            return dt.date.today()

    def set_today(self) -> None:
        self.date_var.set(dt.date.today().isoformat())
        self.refresh()

    def load_computers(self) -> None:
        try:
            computers = _http.get(f"{get_server_url()}/api/v1/computers", timeout=4).json()
        except Exception:
            return
        if not isinstance(computers, list):
            return
        selected = self.host_var.get()
        values = [ALL_HOSTS] + [c["hostname"] for c in computers if isinstance(c, dict) and "hostname" in c]
        self.host_combo["values"] = values
        if selected not in values:
            self.host_var.set(ALL_HOSTS)

    def refresh(self) -> None:
        self.load_computers()
        try:
            limit_val = int(self.limit_var.get())
        except ValueError:
            limit_val = 500

        params = {
            "date": self._parse_date().isoformat(),
            "limit": limit_val,
        }
        if self.host_var.get() != ALL_HOSTS:
            params["hostname"] = self.host_var.get()
        if self.search_var.get().strip():
            params["search"] = self.search_var.get().strip()

        url = get_server_url()
        try:
            response = _http.get(f"{url}/api/v1/logs", params=params, timeout=8)
            if response.status_code == 503:
                self.set_status("База данных недоступна. Проверьте «⚙ Настройки БД».")
                return
            response.raise_for_status()
            logs = response.json()
        except requests.RequestException as exc:
            self.set_status(f"Ошибка загрузки данных: {exc}")
            return

        for item in self.tree.get_children():
            self.tree.delete(item)

        hosts, domains = set(), set()
        self._row_urls = {}
        for index, row in enumerate(logs, start=1):
            raw_url = row.get("url") or ""
            try:
                domains.add(urllib.parse.urlparse(raw_url).netloc or raw_url)
            except ValueError:
                domains.add(raw_url)
            hosts.add(row.get("hostname"))
            iid = self.tree.insert(
                "",
                "end",
                tags=("odd" if index % 2 else "even"),
                values=(
                    index,
                    self._fmt_time(row.get("visited_at")),
                    row.get("hostname") or "—",
                    row.get("ip_address") or "—",
                    row.get("browser_name") or "—",
                    row.get("title") or "—",
                    row.get("display_url") or raw_url or "—",
                ),
            )
            self._row_urls[iid] = raw_url

        cfg = load_settings()
        now = dt.datetime.now().strftime("%H:%M:%S")
        self.stats_var.set(
            f"📊 Показано записей: {len(logs)} (лимит {limit_val})    •    "
            f"Активных ПК: {len(hosts)}    •    Уникальных доменов: {len(domains)}    •    "
            f"БД: {cfg.get('db_name')}@{cfg.get('db_host')}:{cfg.get('db_port')}    •    Обновлено: {now}"
        )
        self._update_port_button()
        self.set_status(
            f"Сеть: {get_lan_server_url()}  •  Локально: {url}  •  Дата: {self._parse_date()}  •  "
            f"ПК: {self.host_var.get()}  •  Ctrl+ЛКМ — открыть ссылку"
        )

    def _auto_refresh(self) -> None:
        self.refresh()
        self.root.after(REFRESH_MS, self._auto_refresh)

    @staticmethod
    def _fmt_time(value) -> str:
        if not value:
            return "—"
        try:
            parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return str(value)
        return parsed.strftime("%d.%m.%Y %H:%M")

    def _open_url_by_click(self, event) -> None:
        item = self.tree.identify_row(event.y)
        if not item:
            return
        url = self._row_urls.get(item)
        if url:
            webbrowser.open(url)

    def export_excel(self) -> None:
        target_date = self._parse_date().isoformat()
        path = filedialog.asksaveasfilename(
            title="Сохранить Excel-отчет",
            defaultextension=".xlsx",
            initialfile=f"web_report_{target_date}.xlsx",
            filetypes=[("Excel-файл", "*.xlsx")],
        )
        if not path:
            return
        try:
            response = _http.get(
                f"{get_server_url()}/api/v1/export/excel",
                params={"date": target_date},
                timeout=60,
            )
            response.raise_for_status()
            with open(path, "wb") as f:
                f.write(response.content)
            messagebox.showinfo("Готово", f"Отчет сохранен:\n{path}")
        except requests.RequestException as exc:
            messagebox.showerror("Ошибка", f"Не удалось сформировать отчет:\n{exc}")

    def open_browser(self) -> None:
        webbrowser.open(get_server_url())


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Панель преподавателя")
    parser.add_argument("--server", action="store_true",
                        help="запустить только веб-сервер (без окна)")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    log("=" * 50)
    log(f"Запуск приложения (PID {os.getpid()}), сервер...")

    # Если передан флаг --server, запускаем Uvicorn без окна и без мьютекса
    if args.server:
        run_server_mode()
        return

    # Защита от открытия второго окна Teacher
    ensure_teacher_single_instance()

    root = tk.Tk()
    TeacherApp(root)

    def on_closing():
        stop_server_process()
        try:
            root.destroy()
        except Exception:
            pass
        os._exit(0)

    root.protocol("WM_DELETE_WINDOW", on_closing)
    root.mainloop()

    stop_server_process()
    os._exit(0)


if __name__ == "__main__":
    main()