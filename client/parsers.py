"""
Парсер истории Chromium-браузеров (поддержка всех профилей и защита от длинного кода).
"""

import os
import shutil
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone

CHROMIUM_EPOCH = datetime(1601, 1, 1)

INTERNAL_PREFIXES = (
    "chrome://",
    "edge://",
    "about:",
    "devtools://",
    "chrome-extension://",
)


def chromium_time_to_datetime(usec: int) -> datetime:
    utc_naive = CHROMIUM_EPOCH + timedelta(microseconds=usec)
    utc_aware = utc_naive.replace(tzinfo=timezone.utc)
    return utc_aware.astimezone().replace(tzinfo=None)


def datetime_to_chromium_time(dt: datetime) -> int:
    if dt.tzinfo is None:
        dt = dt.astimezone()
    utc_naive = dt.astimezone(timezone.utc).replace(tzinfo=None)
    delta = utc_naive - CHROMIUM_EPOCH
    return int(delta.total_seconds() * 1_000_000)


def read_chromium_history(history_path: str, since_ts: int) -> list:
    """Читает посещения из базы History, добавленные ПОСЛЕ since_ts."""
    if not os.path.isfile(history_path):
        return []

    tmp_dir = tempfile.mkdtemp(prefix="monitor_history_")
    tmp_db = os.path.join(tmp_dir, "History")
    conn = None
    try:
        shutil.copy2(history_path, tmp_db)
        conn = sqlite3.connect(f"file:{tmp_db}?mode=ro", uri=True)
        rows = conn.execute(
            """
            SELECT u.url, u.title, v.visit_time
            FROM urls AS u
            JOIN visits AS v ON v.url = u.id
            WHERE v.visit_time > ?
            ORDER BY v.visit_time ASC
            """,
            (since_ts,),
        ).fetchall()

        result = []
        for url, title, visit_time in rows:
            if not url or url.startswith(INTERNAL_PREFIXES):
                continue
            
            # Жестко очищаем от переносов строк и режем длину, чтобы не падала база
            clean_url = url.replace("\r", " ").replace("\n", " ").strip()[:500]
            clean_title = (title or "").replace("\r", " ").replace("\n", " ").strip()[:250]
            
            if not clean_url:
                continue

            result.append(
                {
                    "url": clean_url,
                    "title": clean_title,
                    "visited_at": chromium_time_to_datetime(visit_time).isoformat(
                        sep=" ", timespec="seconds"
                    ),
                }
            )
        return result

    except sqlite3.DatabaseError:
        return []
    finally:
        if conn is not None:
            conn.close()
        shutil.rmtree(tmp_dir, ignore_errors=True)