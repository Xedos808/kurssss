"""
Парсер истории Chromium-браузеров (поддержка всех профилей, лимиты чтения и защита от сбоев).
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
    "browser://",
    "opera://",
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


def read_chromium_history(history_path: str, since_ts: int, limit: int = 500) -> list:
    if not os.path.isfile(history_path):
        return []

    tmp_dir = tempfile.mkdtemp(prefix="monitor_history_")
    tmp_db = os.path.join(tmp_dir, "History")
    conn = None
    try:
        shutil.copy2(history_path, tmp_db)

        wal_source = history_path + "-wal"
        if os.path.isfile(wal_source):
            try:
                shutil.copy2(wal_source, os.path.join(tmp_dir, "History-wal"))
            except OSError:
                pass

        conn = sqlite3.connect(f"file:{tmp_db}?mode=ro", uri=True)
        rows = conn.execute(
            """
            SELECT u.url, u.title, v.visit_time
            FROM urls AS u
            JOIN visits AS v ON v.url = u.id
            WHERE v.visit_time > ?
            ORDER BY v.visit_time ASC
            LIMIT ?
            """,
            (since_ts, max(1, int(limit))),
        ).fetchall()

        result = []
        for url, title, visit_time in rows:
            if not url or url.startswith(INTERNAL_PREFIXES):
                continue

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
                    "_raw_ts": int(visit_time),
                }
            )
        return result

    except (sqlite3.DatabaseError, OSError):
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        shutil.rmtree(tmp_dir, ignore_errors=True)