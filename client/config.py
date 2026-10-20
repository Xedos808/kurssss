"""
Конфигурация клиентского агента.

Значения можно переопределить через переменные окружения, например:
    set MONITOR_SERVER_URL=http://192.168.1.10:8000
"""

import os

# Адрес сервера преподавателя (FastAPI).
SERVER_URL = os.environ.get("MONITOR_SERVER_URL", "http://127.0.0.1:8000")

# Интервал опроса браузеров и отправки данных, секунды.
SEND_INTERVAL = int(os.environ.get("MONITOR_SEND_INTERVAL", "60"))

# Таймаут HTTP-запроса к серверу, секунды.
REQUEST_TIMEOUT = 5

# Максимальное число неотправленных записей, хранящихся между запусками.
# Если сервер долго недоступен, очередь не будет расти бесконечно.
MAX_PENDING = 5000

# Имя файла базы истории внутри профиля браузера (одинаково для всех Chromium).
HISTORY_DB = "History"

# Файл состояния агента: метка последней прочитанной записи + очередь
# неотправленных логов. Хранится в %APPDATA% (C:\Users\<имя>\AppData\Roaming).
STATE_FILE = os.path.join(
    os.environ.get("APPDATA", os.path.expanduser("~")),
    "web_monitor_state.json",
)

# Файл журнала агента (туда пишутся все события). Нужен, потому что
# агент собирается в EXE без окна консоли.
LOG_FILE = os.path.join(
    os.environ.get("APPDATA", os.path.expanduser("~")),
    "web_monitor_agent.log",
)

# Корневая папка локальных данных пользователя (%LOCALAPPDATA%).
LOCAL_APPDATA = os.environ.get("LOCALAPPDATA", "")

# Пути к папкам профилей Chromium-браузеров относительно %LOCALAPPDATA%.
# «Default» — стандартный профиль пользователя.
BROWSER_PROFILES = {
    "Google Chrome": os.path.join(
        LOCAL_APPDATA, "Google", "Chrome", "User Data", "Default"
    ),
    "Microsoft Edge": os.path.join(
        LOCAL_APPDATA, "Microsoft", "Edge", "User Data", "Default"
    ),
    "Яндекс.Браузер": os.path.join(
        LOCAL_APPDATA, "Yandex", "YandexBrowser", "User Data", "Default"
    ),
}