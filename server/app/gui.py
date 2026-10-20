"""
Десктоп-приложение преподавателя (Tkinter).

Архитектура:
    * сервер FastAPI запускается ОТДЕЛЬНЫМ ПРОЦЕССОМ (режим --server),
      поэтому он работает постоянно, даже когда окно закрыто;
    * окно (GUI) — это «клиент», который подключается к серверу по HTTP
      и показывает данные: таблицу посещений, статистику, фильтры.

Режимы запуска:
    WebMonitorTeacher.exe            — окно преподавателя (поднимает сервер при необходимости);
    WebMonitorTeacher.exe --server   — только сервер, без окна (используется GUI автоматически).

Лог: %APPDATA%\web_monitor_gui.log
"""

import argparse
import datetime as dt
import os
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
from tkcalendar import Calendar, DateEntry

# Абсолютный импорт конфигурации: работает и как модуль, и внутри EXE.
from server.config import SERVER_HOST, SERVER_PORT

SERVER_URL = f"http://127.0.0.1:{SERVER_PORT}"

# Интервал автообновления таблицы и повторных попыток поднять сервер.
REFRESH_MS = 30_000
RETRY_SERVER_MS = 5_000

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
WIDTHS = {"num": 45, "time": 130, "host": 140, "ip": 115, "browser": 125, "title": 280, "url": 340}

# Первый пункт фильтра «Компьютер».
ALL_HOSTS = "— Все ПК —"

ACCENT = "#2f5496"
SUCCESS = "#2e7d32"
HEADER_BG = "#1f3a68"


# ---------------------------------------------------------------------------
# Логирование и потоки
# ---------------------------------------------------------------------------

def log(message: str) -> None:
    """Пишет сообщение в консоль (если есть) и в лог-файл."""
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
    """
    В EXE без консоли (--windowed) sys.stdout/stderr равны None,
    а uvicorn требует метод isatty(). Подменяем потоки заглушками.
    """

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
# Сервер: отдельный процесс
# ---------------------------------------------------------------------------

def server_is_available() -> bool:
    """True, если локальный сервер отвечает на запросы."""
    try:
        requests.get(f"{SERVER_URL}/api/v1/computers", timeout=2)
        return True
    except requests.RequestException:
        return False


def start_server_process() -> None:
    """
    Запускает сервер отдельным процессом (этот же EXE с аргументом --server).
    Процесс не привязан к окну: закрытие окна его не останавливает.
    """
    if getattr(sys, "frozen", False):
        # Собранный EXE: запускаем сам себя в серверном режиме.
        command = [sys.executable, "--server"]
    else:
        # Режим разработки: python -m server.app.gui --server
        command = [sys.executable, "-m", "server.app.gui", "--server"]

    flags = 0
    if os.name == "nt":
        # Отдельный процесс без окна и без привязки к консоли.
        flags = (
            subprocess.DETACHED_PROCESS
            | subprocess.CREATE_NO_WINDOW
            | subprocess.CREATE_NEW_PROCESS_GROUP
        )
    subprocess.Popen(
        command,
        cwd=os.getcwd(),
        creationflags=flags,
        stdin=None,
        stdout=None,
        stderr=None,
        close_fds=True,
    )
    log(f"запущен отдельный серверный процесс: {' '.join(command)}")


def run_server_mode() -> None:
    """Режим --server: поднимает только веб-сервер и работает, пока жив процесс."""
    _patch_console_streams()
    # Все сообщения uvicorn (включая трейсы ошибок запросов) пишем в лог-файл,
    # иначе в EXE без консоли причины ошибок были бы не видны.
    import logging

    logging.basicConfig(
        filename=LOG_FILE,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        from server.app.main import app
        import uvicorn

        log(f"серверный процесс слушает {SERVER_HOST}:{SERVER_PORT}")
        uvicorn.run(app, host=SERVER_HOST, port=SERVER_PORT, log_level="info")
    except Exception:
        log("серверный процесс упал:\n" + traceback.format_exc())


def wait_server(timeout: float = 25.0) -> bool:
    """Ждет готовности сервера. Возвращает True при успехе."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if server_is_available():
            return True
        time.sleep(0.5)
    return False


# ---------------------------------------------------------------------------
# Десктопное окно
# ---------------------------------------------------------------------------

class TeacherApp:
    """Главное окно: шапка, фильтры, статистика, таблица, статус-бар."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self._apply_style()

        root.title("Мониторинг веб-активности — панель преподавателя")
        root.geometry("1240x720")
        root.minsize(1000, 560)

        self.date_var = tk.StringVar(value=dt.date.today().isoformat())
        self.host_var = tk.StringVar(value=ALL_HOSTS)
        self.stats_var = tk.StringVar(value="Загрузка данных…")

        self._build_header()
        self._build_toolbar()
        self._build_stats()
        self._build_table()
        self._build_statusbar()

        # Соответствие «строка таблицы -> URL» для открытия ссылок по Ctrl+ЛКМ.
        self._row_urls = {}
        self.tree.bind("<Control-Button-1>", self._open_url_by_click)

        log("окно приложения открыто")
        self.connect()

        root.after(REFRESH_MS, self._auto_refresh)
        root.after(RETRY_SERVER_MS, self._auto_retry_server)

    # -------------------- Стили --------------------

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
        style.configure("TLabelframe", background="#ffffff")
        style.configure("TLabelframe.Label", background="#ffffff", foreground=ACCENT,
                        font=("Segoe UI", 9, "bold"))

        style.configure("TLabel", font=("Segoe UI", 10))
        style.configure("Stats.TLabel", background="#ffffff", foreground="#1f2430",
                        font=("Segoe UI", 10, "bold"))

        style.configure("Accent.TButton", background=ACCENT, foreground="#ffffff",
                        font=("Segoe UI", 10, "bold"), padding=(14, 8))
        style.map("Accent.TButton", background=[("active", "#1f3a68")])

        style.configure("Success.TButton", background=SUCCESS, foreground="#ffffff",
                        font=("Segoe UI", 10, "bold"), padding=(14, 8))
        style.map("Success.TButton", background=[("active", "#1b5e20")])

        style.configure("Secondary.TButton", background="#e3e9f2", foreground="#1f2430",
                        font=("Segoe UI", 10), padding=(12, 8))
        style.map("Secondary.TButton", background=[("active", "#cbd8ec")])

        style.configure("Treeview", rowheight=26, background="#ffffff",
                        fieldbackground="#ffffff", font=("Segoe UI", 10))
        style.configure("Treeview.Heading", font=("Segoe UI", 10, "bold"),
                        background="#dce6f5", foreground="#1f3a68")

        style.configure("Status.TLabel", background="#f4f6f9", foreground="#4a5568",
                        font=("Segoe UI", 9), relief="sunken")

    # -------------------- Построение --------------------

    def _build_header(self) -> None:
        header = ttk.Frame(self.root, style="Header.TFrame", padding=(18, 12))
        header.pack(fill="x")
        ttk.Label(header, text="🖥️ Мониторинг веб-активности", style="Title.TLabel").pack(side="left")
        ttk.Label(header, text="Панель преподавателя  •  курсовой проект", style="Subtitle.TLabel"
                  ).pack(side="right", pady=(12, 0))

    def _build_toolbar(self) -> None:
        bar = ttk.Frame(self.root, style="Toolbar.TFrame", padding=(12, 10))
        bar.pack(fill="x")

        # ---- Выбор даты (календарь) ----
        ttk.Label(bar, text="Дата:", style="TLabel").pack(side="left")
        # DateEntry из tkcalendar: поле с кнопкой выпадающего календаря.
        self.date_entry = DateEntry(
            bar,
            textvariable=self.date_var,
            width=12,
            date_pattern="yyyy-mm-dd",
            locale="ru_RU",
            font=("Segoe UI", 11),
            background="#ffffff",
            foreground="#1f2430",
            selectbackground=ACCENT,
            selectforeground="#ffffff",
        )
        self.date_entry.pack(side="left", padx=2)
        self.date_entry.bind("<<DateEntrySelected>>", lambda _e: self.refresh())
        ttk.Button(bar, text="Сегодня", style="Secondary.TButton",
                   command=self.set_today).pack(side="left", padx=(0, 14))

        # ---- Фильтр по компьютеру ----
        ttk.Label(bar, text="Компьютер:", style="TLabel").pack(side="left")
        self.host_combo = ttk.Combobox(bar, textvariable=self.host_var,
                                       state="readonly", width=26, font=("Segoe UI", 10))
        self.host_combo["values"] = [ALL_HOSTS]
        self.host_combo.pack(side="left", padx=(4, 14))
        self.host_combo.bind("<<ComboboxSelected>>", lambda _e: self.refresh())

        # ---- Кнопки ----
        ttk.Button(bar, text="⟳ Обновить", style="Accent.TButton",
                   command=self.refresh).pack(side="left", padx=3)
        ttk.Button(bar, text="⬇ Выгрузить в Excel", style="Success.TButton",
                   command=self.export_excel).pack(side="left", padx=3)
        ttk.Button(bar, text="Открыть в браузере", style="Secondary.TButton",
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
        self.status_var = tk.StringVar(value="Подключение к серверу…")
        ttk.Label(self.root, textvariable=self.status_var, style="Status.TLabel",
                  padding=(10, 5)).pack(side="bottom", fill="x")

    # -------------------- Данные --------------------

    def set_status(self, text: str) -> None:
        self.status_var.set(text)

    def connect(self) -> None:
        """Поднимает сервер (если нужно) и загружает данные."""
        if server_is_available():
            self.set_status(f"Сервер работает: {SERVER_URL}")
            self.load_computers()
            self.refresh()
        else:
            start_server_process()
            if wait_server():
                self.set_status(f"Сервер поднят: {SERVER_URL}")
                self.load_computers()
                self.refresh()
            else:
                self.set_status(f"Сервер не запустился. Подробности: {LOG_FILE}")

    def _auto_retry_server(self) -> None:
        """Периодически проверяет сервер и поднимает его при необходимости."""
        if not server_is_available():
            start_server_process()
            if server_is_available():
                self.set_status("Сервер восстановлен автоматически.")
                self.load_computers()
                self.refresh()
        self.root.after(RETRY_SERVER_MS, self._auto_retry_server)

    # -------------------- Фильтры по дате --------------------

    def _parse_date(self) -> dt.date:
        try:
            return dt.date.fromisoformat(self.date_var.get().strip())
        except ValueError:
            return dt.date.today()

    def _set_date(self, value: dt.date) -> None:
        self.date_var.set(value.isoformat())
        self.refresh()

    def set_today(self) -> None:
        self._set_date(dt.date.today())

    # -------------------- Загрузка данных --------------------

    def load_computers(self) -> None:
        """Обновляет список компьютеров в фильтре (первый пункт — «Все ПК»)."""
        try:
            computers = requests.get(f"{SERVER_URL}/api/v1/computers", timeout=5).json()
        except requests.RequestException:
            return
        selected = self.host_var.get()
        values = [ALL_HOSTS] + [c["hostname"] for c in computers]
        self.host_combo["values"] = values
        if selected not in values:
            self.host_var.set(ALL_HOSTS)

    def refresh(self) -> None:
        """Загружает логи по дате и ПК, заполняет таблицу и статистику."""
        params = {"date": self._parse_date().isoformat(), "limit": 2000}
        if self.host_var.get() != ALL_HOSTS:
            params["hostname"] = self.host_var.get()

        try:
            response = requests.get(f"{SERVER_URL}/api/v1/logs", params=params, timeout=10)
            response.raise_for_status()
            logs = response.json()
        except requests.RequestException as exc:
            self.set_status(f"Ошибка загрузки данных: {exc}")
            return

        # Заполняем таблицу (строки с чередующейся подсветкой).
        for item in self.tree.get_children():
            self.tree.delete(item)

        hosts, domains = set(), set()
        self._row_urls = {}
        for index, row in enumerate(logs, start=1):
            url = row.get("url") or ""
            try:
                domains.add(urllib.parse.urlparse(url).netloc or url)
            except ValueError:
                domains.add(url)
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
                    row.get("display_url") or row.get("url") or "—",
                ),
            )
            # Запоминаем сырой URL строки для открытия по Ctrl+ЛКМ.
            self._row_urls[iid] = url

        now = dt.datetime.now().strftime("%H:%M:%S")
        self.stats_var.set(
            f"📊 Записей: {len(logs)}    •    Активных ПК: {len(hosts)}    •    "
            f"Уникальных доменов: {len(domains)}    •    Обновлено: {now}"
        )
        self.set_status(
            f"Сервер: {SERVER_URL}  •  Дата: {self._parse_date()}  •  "
            f"Фильтр: {self.host_var.get()}  •  Ctrl+ЛКМ — открыть ссылку"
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

    # -------------------- Действия --------------------

    def _open_url_by_click(self, event) -> None:
        """
        Открывает ссылку из строки таблицы при нажатии Ctrl + левая кнопка мыши.

        Работает как в браузере: наводите курсор на строку, жмете Ctrl+ЛКМ —
        сайт открывается в стандартном браузере.
        """
        item = self.tree.identify_row(event.y)
        if not item:
            return
        url = self._row_urls.get(item)
        if url:
            webbrowser.open(url)

    def export_excel(self) -> None:
        """Скачивает суточный Excel-отчет и сохраняет его по выбору пользователя."""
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
            response = requests.get(
                f"{SERVER_URL}/api/v1/export/excel",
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
        """Открывает веб-версию панели в браузере."""
        webbrowser.open(SERVER_URL)


# ---------------------------------------------------------------------------
# Точка входа
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Панель преподавателя")
    parser.add_argument("--server", action="store_true",
                        help="запустить только веб-сервер (без окна)")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    log("=" * 50)
    log(f"Запуск приложения (PID {os.getpid()}), сервер: {SERVER_URL}")

    if args.server:
        # Серверный процесс: работает без окна, пока жив.
        run_server_mode()
        return

    # Обычный запуск: окно преподавателя.
    root = tk.Tk()
    TeacherApp(root)
    root.mainloop()
    log("окно закрыто (сервер продолжает работу)")


if __name__ == "__main__":
    main()