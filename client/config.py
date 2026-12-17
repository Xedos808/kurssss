"""
Конфигурация клиентского агента.

Значения можно переопределить через переменные окружения, например:
    set MONITOR_SERVER_URL=http://192.168.1.10:8000
"""

import os

# Адрес сервера преподавателя (FastAPI).
SERVER_URL = os.environ.get("MONITOR_SERVER_URL", "http://127.0.0.1:8000")

# Служебный UDP-порт для автопоиска сервера преподавателя в локальной сети (при смене IP или порта).
DISCOVERY_PORT = int(os.environ.get("MONITOR_DISCOVERY_PORT", "45888"))

# Интервал опроса браузеров и отправки данных, секунды.
SEND_INTERVAL = int(os.environ.get("MONITOR_SEND_INTERVAL", "60"))

# Таймаут HTTP-запроса к серверу, секунды.
REQUEST_TIMEOUT = 10

# Лимит чтения записей из одного профиля за один цикл (чтобы не вешать ПК).
MAX_READ_PER_PROFILE = int(os.environ.get("MONITOR_MAX_READ_PROFILE", "500"))

# Максимальный размер пакета для разовой отправки на сервер.
MAX_BATCH_SIZE = int(os.environ.get("MONITOR_MAX_BATCH_SIZE", "500"))

# Максимальное число неотправленных записей, хранящихся между запусками.
MAX_PENDING = 3000

# Имя файла базы истории внутри профиля браузера (одинаково для всех Chromium).
HISTORY_DB = "History"

# Файл состояния агента: метка последней прочитанной записи + очередь
# неотправленных логов. Хранится в %APPDATA%.
APPDATA_DIR = os.environ.get("APPDATA", os.path.expanduser("~"))

STATE_FILE = os.path.join(APPDATA_DIR, "web_monitor_state.json")
LOG_FILE = os.path.join(APPDATA_DIR, "web_monitor_agent.log")

# Корневая папка локальных данных пользователя (%LOCALAPPDATA%).
LOCAL_APPDATA = os.environ.get("LOCALAPPDATA", "")

# Корневые папки User Data Chromium-браузеров (для поиска ВСЕХ профилей: Default, Profile 1 и т.д.).
BROWSER_USER_DATA = {
    "Google Chrome": os.path.join(
        LOCAL_APPDATA, "Google", "Chrome", "User Data"
    ),
    "Microsoft Edge": os.path.join(
        LOCAL_APPDATA, "Microsoft", "Edge", "User Data"
    ),
    "Яндекс.Браузер": os.path.join(
        LOCAL_APPDATA, "Yandex", "YandexBrowser", "User Data"
    ),
}

# Оставлено для обратной совместимости
BROWSER_PROFILES = BROWSER_USER_DATA