"""Persistent storage for web admin, config, download records and file index."""

import hashlib
import json
import os
import sqlite3
import time
from typing import Any, Dict, List, Optional


def _default_db_path() -> str:
    return os.path.join(os.path.abspath("."), "data", "app.db")


class Storage:
    """Small SQLite-backed storage.

    A new connection is opened per operation so it is safe to use from both the
    asyncio loop and Flask worker threads.
    """

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or _default_db_path()
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS download_queue (
                    chat_id TEXT NOT NULL,
                    message_id INTEGER NOT NULL,
                    node_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (chat_id, message_id)
                );

                CREATE TABLE IF NOT EXISTS download_progress (
                    chat_id TEXT NOT NULL,
                    message_id INTEGER NOT NULL,
                    file_name TEXT,
                    down_byte INTEGER DEFAULT 0,
                    total_size INTEGER DEFAULT 0,
                    download_speed REAL DEFAULT 0,
                    status TEXT DEFAULT 'downloading',
                    error TEXT DEFAULT '',
                    instant INTEGER DEFAULT 0,
                    task_id INTEGER,
                    started_at REAL,
                    updated_at REAL,
                    PRIMARY KEY (chat_id, message_id)
                );

                CREATE TABLE IF NOT EXISTS download_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id TEXT,
                    message_id INTEGER,
                    file_name TEXT,
                    file_path TEXT,
                    file_size INTEGER DEFAULT 0,
                    down_byte INTEGER DEFAULT 0,
    media_type TEXT,
    status TEXT,
    error TEXT,
    instant INTEGER DEFAULT 0,
    task_id INTEGER,
                    started_at REAL,
                    finished_at REAL,
                    UNIQUE (chat_id, message_id)
                );

                CREATE TABLE IF NOT EXISTS file_index (
                    path TEXT PRIMARY KEY,
                    size INTEGER DEFAULT 0,
                    modified_at REAL DEFAULT 0,
                    media_type TEXT,
                    chat_id TEXT,
                    message_id INTEGER,
                    file_unique_id TEXT DEFAULT '',
                    content_hash TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT,
                    chat_id TEXT,
                    status TEXT,
                    detail TEXT,
                    created_at REAL,
                    updated_at REAL
                );

                CREATE TABLE IF NOT EXISTS chat_titles (
                    chat_id TEXT PRIMARY KEY,
                    title TEXT DEFAULT '',
                    updated_at REAL
                );

                CREATE INDEX IF NOT EXISTS idx_records_time
                    ON download_records(finished_at DESC);
                CREATE INDEX IF NOT EXISTS idx_records_status
                    ON download_records(status);
                """
            )

            columns = {
                row[1] for row in conn.execute("PRAGMA table_info(download_queue)")
            }
            if "display_name" not in columns:
                conn.execute("ALTER TABLE download_queue ADD COLUMN display_name TEXT")

            progress_columns = {
                row[1] for row in conn.execute("PRAGMA table_info(download_progress)")
            }
            if "error" not in progress_columns:
                conn.execute(
                    "ALTER TABLE download_progress ADD COLUMN error TEXT DEFAULT ''"
                )
            if "instant" not in progress_columns:
                conn.execute(
                    "ALTER TABLE download_progress ADD COLUMN instant INTEGER DEFAULT 0"
                )

            record_columns = {
                row[1] for row in conn.execute("PRAGMA table_info(download_records)")
            }
            if "down_byte" not in record_columns:
                conn.execute(
                    "ALTER TABLE download_records ADD COLUMN down_byte INTEGER DEFAULT 0"
                )
                conn.execute(
                    "UPDATE download_records SET down_byte = file_size "
                    "WHERE status = 'success'"
                )
            if "instant" not in record_columns:
                conn.execute(
                    "ALTER TABLE download_records ADD COLUMN instant INTEGER DEFAULT 0"
                )

            file_columns = {
                row[1] for row in conn.execute("PRAGMA table_info(file_index)")
            }
            for name, definition in (
                ("file_unique_id", "TEXT DEFAULT ''"),
                ("content_hash", "TEXT DEFAULT ''"),
            ):
                if name not in file_columns:
                    conn.execute(
                        f"ALTER TABLE file_index ADD COLUMN {name} {definition}"
                    )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_file_unique "
                "ON file_index(file_unique_id, size)"
            )

            # Older schemas allowed one row per attempt, which made the
            # completed list show the same task many times. Keep the newest
            # row per task and enforce one history record from now on.
            conn.execute(
                """
                DELETE FROM download_records
                WHERE id NOT IN (
                    SELECT MAX(id) FROM download_records
                    GROUP BY chat_id, message_id
                )
                """
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_records_task
                ON download_records(chat_id, message_id)
                """
            )

    # ------------------------------------------------------------------
    # chat titles
    # ------------------------------------------------------------------
    def save_chat_title(self, chat_id, title: str) -> None:
        """Remember the display title of a chat for history/task listings."""
        text = str(title or "").strip()
        if not text or str(chat_id) == text:
            return
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO chat_titles(chat_id, title, updated_at)
                VALUES(?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    title = excluded.title,
                    updated_at = excluded.updated_at
                """,
                (str(chat_id), text, time.time()),
            )

    def get_chat_titles(self, chat_ids: List[Any]) -> Dict[str, str]:
        ids = sorted({str(chat_id) for chat_id in chat_ids if chat_id is not None})
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT chat_id, title FROM chat_titles WHERE chat_id IN ({placeholders})",
                tuple(ids),
            ).fetchall()
        return {row["chat_id"]: row["title"] for row in rows}

    def get_chat_ids_without_title(self, limit: int = 100) -> List[str]:
        """Chat ids referenced by records but not yet resolved to a title."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT r.chat_id AS chat_id
                FROM download_records r
                LEFT JOIN chat_titles t ON t.chat_id = r.chat_id
                WHERE r.chat_id IS NOT NULL AND r.chat_id != ''
                  AND (t.title IS NULL OR t.title = '')
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [row["chat_id"] for row in rows]

    # ------------------------------------------------------------------
    # settings
    # ------------------------------------------------------------------
    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except (TypeError, ValueError):
            return row["value"]

    def get_max_task_id(self) -> int:
        """Highest task id used by existing records."""
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT MAX(task_id) AS n FROM download_records"
                ).fetchone()
            return int(row["n"] or 0)
        except Exception:
            return 0

    def set_setting(self, key: str, value: Any) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO settings(key, value, updated_at) VALUES(?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, json.dumps(value, ensure_ascii=False), time.time()),
            )

    def get_config(self) -> Optional[Dict[str, Any]]:
        value = self.get_setting("config")
        return value if isinstance(value, dict) and value else None

    def save_config(self, config: Dict[str, Any]) -> None:
        self.set_setting("config", config)

    def get_app_data(self) -> Optional[Dict[str, Any]]:
        value = self.get_setting("app_data")
        return value if isinstance(value, dict) else None

    def save_app_data(self, data: Dict[str, Any]) -> None:
        self.set_setting("app_data", data)

    # ------------------------------------------------------------------
    # admin password
    # ------------------------------------------------------------------
    @staticmethod
    def _hash_password(password: str, salt: str) -> str:
        return hashlib.sha256((salt + password).encode("utf-8")).hexdigest()

    def has_admin_password(self) -> bool:
        return bool(self.get_setting("admin_password_hash"))

    def set_admin_password(self, password: str) -> None:
        salt = os.urandom(16).hex()
        self.set_setting("admin_password_salt", salt)
        self.set_setting("admin_password_hash", self._hash_password(password, salt))

    def verify_admin_password(self, password: str) -> bool:
        salt = self.get_setting("admin_password_salt")
        expected = self.get_setting("admin_password_hash")
        if not salt or not expected:
            return False
        return self._hash_password(password, salt) == expected

    # ------------------------------------------------------------------
    # download progress / records
    # ------------------------------------------------------------------
    def upsert_progress(self, item: Dict[str, Any]) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO download_progress(
                    chat_id, message_id, file_name, down_byte, total_size,
                    download_speed, status, error, instant, task_id,
                    started_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chat_id, message_id) DO UPDATE SET
                    file_name = excluded.file_name,
                    down_byte = excluded.down_byte,
                    total_size = excluded.total_size,
                    download_speed = excluded.download_speed,
                    status = excluded.status,
                    error = CASE
                        WHEN excluded.error = '' THEN download_progress.error
                        ELSE excluded.error
                    END,
                    instant = CASE
                        WHEN excluded.instant = 1 THEN 1
                        ELSE download_progress.instant
                    END,
                    task_id = excluded.task_id,
                    updated_at = excluded.updated_at
                """,
                (
                    str(item.get("chat_id", "")),
                    int(item.get("message_id", 0)),
                    item.get("file_name", ""),
                    int(item.get("down_byte", 0)),
                    int(item.get("total_size", 0)),
                    float(item.get("download_speed", 0)),
                    item.get("status", "downloading"),
                    str(item.get("error", "") or ""),
                    int(bool(item.get("instant", False))),
                    item.get("task_id"),
                    item.get("started_at", now),
                    now,
                ),
            )

    def get_progress(self, active_only: bool = True) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM download_progress"
        params: tuple = ()
        if active_only:
            sql += (
                " WHERE status IN "
                "('downloading', 'pending', 'queued', 'interrupted', 'paused')"
            )
        sql += " ORDER BY updated_at DESC LIMIT 200"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def set_progress_status(
        self, chat_id, message_id: int, status: str, error: Optional[str] = None
    ) -> None:
        """Update only the status of a progress row, preserving byte counts."""
        with self._connect() as conn:
            if error is not None:
                conn.execute(
                    "UPDATE download_progress SET status = ?, error = ?, "
                    "download_speed = 0, updated_at = ? "
                    "WHERE chat_id = ? AND message_id = ?",
                    (status, str(error), time.time(), str(chat_id), int(message_id)),
                )
            elif status == "downloading":
                # A stale "program restarted" error must not survive a real
                # retry, otherwise the task page keeps showing it forever.
                conn.execute(
                    "UPDATE download_progress SET status = ?, error = '', "
                    "download_speed = 0, updated_at = ? "
                    "WHERE chat_id = ? AND message_id = ?",
                    (status, time.time(), str(chat_id), int(message_id)),
                )
            else:
                conn.execute(
                    "UPDATE download_progress SET status = ?, download_speed = 0, "
                    "updated_at = ? WHERE chat_id = ? AND message_id = ?",
                    (status, time.time(), str(chat_id), int(message_id)),
                )

    def set_record_status(self, chat_id, message_id: int, status: str) -> None:
        """Sync a history row's status when a task (re)starts downloading.

        download_records is the source of truth for the dashboard counters. A
        task interrupted by a previous restart keeps an "interrupted" record;
        once the worker picks it up again it is no longer interrupted, so move
        that record to "downloading" too. Terminal states are left untouched so
        a finished/skipped/failed task never flips back just because it was
        re-queued by mistake.
        """
        with self._connect() as conn:
            conn.execute(
                "UPDATE download_records SET status = ?, error = '', "
                "finished_at = ? WHERE chat_id = ? AND message_id = ? "
                "AND status IN ('downloading', 'pending', 'queued', 'interrupted')",
                (status, time.time(), str(chat_id), int(message_id)),
            )

    def get_progress_item(self, chat_id, message_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM download_progress WHERE chat_id = ? AND message_id = ?",
                (str(chat_id), int(message_id)),
            ).fetchone()
        return dict(row) if row else None

    def clear_progress(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM download_progress")

    def mark_progress_interrupted(self) -> None:
        """Mark unfinished progress rows as interrupted and record partial bytes."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM download_progress "
                "WHERE status IN ('downloading', 'pending', 'interrupted')"
            ).fetchall()
            now = time.time()
            for row in rows:
                file_name = os.path.basename(str(row["file_name"] or "").replace("\\", "/"))
                down_byte = int(row["down_byte"] or 0)
                total_size = int(row["total_size"] or 0)
                conn.execute(
                    "UPDATE download_progress SET status = 'interrupted', "
                    "download_speed = 0, "
                    "error = CASE WHEN error = '' THEN ? ELSE error END "
                    "WHERE chat_id = ? AND message_id = ?",
                    ("程序重启导致任务中断", row["chat_id"], row["message_id"]),
                )
                changed = conn.execute(
                    """
                    UPDATE download_records
                    SET status = 'interrupted', file_name = ?, file_size = ?,
                        down_byte = ?, finished_at = ?
                    WHERE chat_id = ? AND message_id = ?
                      AND status IN ('downloading', 'pending', 'queued', 'interrupted')
                    """,
                    (
                        file_name,
                        total_size,
                        down_byte,
                        now,
                        row["chat_id"],
                        row["message_id"],
                    ),
                )
                if changed.rowcount == 0:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO download_records(
                            chat_id, message_id, file_name, file_size, down_byte,
                            media_type, status, task_id, started_at, finished_at
                        ) VALUES(?, ?, ?, ?, ?, '', 'interrupted', ?, ?, ?)
                        """,
                        (
                            row["chat_id"],
                            row["message_id"],
                            file_name,
                            total_size,
                            down_byte,
                            row["task_id"],
                            row["started_at"] or now,
                            now,
                        ),
                    )

    # ------------------------------------------------------------------
    # resumable download queue
    # ------------------------------------------------------------------
    def upsert_queue(
        self, chat_id, message_id: int, node_json: str, display_name: str = ""
    ) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO download_queue(
                    chat_id, message_id, node_json, display_name, status,
                    created_at, updated_at
                ) VALUES(?, ?, ?, ?, 'queued', ?, ?)
                ON CONFLICT(chat_id, message_id) DO UPDATE SET
                    node_json = excluded.node_json,
                    display_name = excluded.display_name,
                    status = 'queued',
                    updated_at = excluded.updated_at
                """,
                (str(chat_id), int(message_id), node_json, display_name, now, now),
            )

    def get_pending_queue(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM download_queue "
                "WHERE status IN ('queued', 'downloading') ORDER BY created_at"
            ).fetchall()
        return [dict(row) for row in rows]

    def get_queue_item(self, chat_id, message_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM download_queue WHERE chat_id = ? AND message_id = ?",
                (str(chat_id), int(message_id)),
            ).fetchone()
        return dict(row) if row else None

    def set_task_paused(self, chat_id, message_id: int, paused: bool) -> None:
        """Persist a per-task pause state without deleting its progress."""
        queue_status = "paused" if paused else "queued"
        progress_status = "paused" if paused else "queued"
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "UPDATE download_queue SET status = ?, updated_at = ? "
                "WHERE chat_id = ? AND message_id = ?",
                (queue_status, now, str(chat_id), int(message_id)),
            )
            conn.execute(
                "UPDATE download_progress SET status = ?, download_speed = 0, "
                "updated_at = ? WHERE chat_id = ? AND message_id = ?",
                (progress_status, now, str(chat_id), int(message_id)),
            )

    def update_queue_status(self, chat_id, message_id: int, status: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE download_queue SET status = ?, updated_at = ? "
                "WHERE chat_id = ? AND message_id = ?",
                (status, time.time(), str(chat_id), int(message_id)),
            )

    def clear_finished_queue(self) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM download_queue "
                "WHERE status NOT IN ('queued', 'downloading')"
            )

    def delete_task(self, chat_id, message_id: int) -> None:
        """Remove a task from queue, live progress and history entirely."""
        key = (str(chat_id), int(message_id))
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM download_queue WHERE chat_id = ? AND message_id = ?", key
            )
            conn.execute(
                "DELETE FROM download_progress WHERE chat_id = ? AND message_id = ?", key
            )
            conn.execute(
                "DELETE FROM download_records WHERE chat_id = ? AND message_id = ?", key
            )

    def add_record(self, record: Dict[str, Any]) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO download_records(
                    chat_id, message_id, file_name, file_path, file_size,
                    down_byte, media_type, status, error, instant, task_id,
                    started_at, finished_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(record.get("chat_id", "")),
                    int(record.get("message_id", 0)),
                    record.get("file_name", ""),
                    record.get("file_path", ""),
                    int(record.get("file_size", 0)),
                    int(record.get("down_byte", record.get("file_size", 0) or 0)),
                    record.get("media_type", ""),
                    record.get("status", ""),
                    record.get("error", ""),
                    int(bool(record.get("instant", False))),
                    record.get("task_id"),
                    record.get("started_at", now),
                    record.get("finished_at", now),
                ),
            )

    def list_records(
        self,
        limit: int = 50,
        offset: int = 0,
        status: Optional[str] = None,
        keyword: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if keyword:
            clauses.append(
                "(file_name LIKE ? OR chat_id LIKE ? OR "
                "(SELECT title FROM chat_titles WHERE chat_id = download_records.chat_id) LIKE ?)"
            )
            params.extend([f"%{keyword}%", f"%{keyword}%", f"%{keyword}%"])
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.extend([limit, offset])
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM download_records"
                + where
                + " ORDER BY finished_at DESC LIMIT ? OFFSET ?",
                tuple(params),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_record_item(self, chat_id, message_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM download_records WHERE chat_id = ? AND message_id = ? "
                "ORDER BY finished_at DESC LIMIT 1",
                (str(chat_id), int(message_id)),
            ).fetchone()
        return dict(row) if row else None

    def count_records(self, status: Optional[str] = None) -> int:
        sql = "SELECT COUNT(*) AS n FROM download_records"
        params: tuple = ()
        if status:
            sql += " WHERE status = ?"
            params = (status,)
        with self._connect() as conn:
            row = conn.execute(sql, params).fetchone()
        return int(row["n"]) if row else 0

    def get_stats(self) -> Dict[str, Any]:
        """Statistics for the dashboard.

        All history rows are counted so the numbers match the history page.
        ``total_bytes`` uses the bytes actually written to disk, which keeps
        interrupted downloads visible instead of reporting 0 B.
        """
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END), 0) AS success,
                    COALESCE(SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END), 0) AS failed,
                    COALESCE(SUM(CASE WHEN status = 'skipped' THEN 1 ELSE 0 END), 0) AS skipped,
                    COALESCE(SUM(CASE WHEN status = 'interrupted' THEN 1 ELSE 0 END), 0) AS interrupted,
                    COALESCE(SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END), 0) AS cancelled,
                    COALESCE(SUM(down_byte), 0) AS total_bytes
                FROM download_records
                """
            ).fetchone()
        return dict(row) if row else {}

    def count_active_tasks(self) -> int:
        """Number of unique tasks currently queued or downloading."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS n FROM (
                    SELECT chat_id, message_id, status FROM download_progress
                    UNION ALL
                    SELECT q.chat_id, q.message_id, q.status
                    FROM download_queue q
                    WHERE NOT EXISTS (
                        SELECT 1 FROM download_progress p
                        WHERE p.chat_id = q.chat_id AND p.message_id = q.message_id
                    )
                ) WHERE status IN ('downloading', 'pending', 'queued', 'paused')
                """
            ).fetchone()
        return int(row["n"]) if row else 0

    # ------------------------------------------------------------------
    # file index
    # ------------------------------------------------------------------
    def upsert_file(self, item: Dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO file_index(
                    path, size, modified_at, media_type, chat_id, message_id,
                    file_unique_id, content_hash
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    size = excluded.size,
                    modified_at = excluded.modified_at,
                    media_type = excluded.media_type,
                    chat_id = excluded.chat_id,
                    message_id = excluded.message_id,
                    file_unique_id = CASE
                        WHEN excluded.file_unique_id != ''
                        THEN excluded.file_unique_id
                        ELSE file_index.file_unique_id
                    END,
                    content_hash = CASE
                        WHEN excluded.content_hash != ''
                        THEN excluded.content_hash
                        ELSE file_index.content_hash
                    END
                """,
                (
                    item["path"],
                    int(item.get("size", 0)),
                    float(item.get("modified_at", 0)),
                    item.get("media_type", ""),
                    item.get("chat_id", ""),
                    item.get("message_id"),
                    str(item.get("file_unique_id", "") or ""),
                    str(item.get("content_hash", "") or ""),
                ),
            )

    def find_files_by_unique_id(
        self, unique_id: str, size: int = 0
    ) -> List[Dict[str, Any]]:
        if not unique_id:
            return []
        sql = "SELECT * FROM file_index WHERE file_unique_id = ?"
        params: List[Any] = [unique_id]
        if size:
            sql += " AND size = ?"
            params.append(int(size))
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [dict(row) for row in rows]

    def find_files_by_size(self, size: int) -> List[Dict[str, Any]]:
        if not size:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM file_index WHERE size = ?", (int(size),)
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_file_index(self, path: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM file_index WHERE path = ?", (path,))

    def list_files(self, keyword: Optional[str] = None, limit: int = 500) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM file_index"
        params: List[Any] = []
        if keyword:
            sql += " WHERE path LIKE ?"
            params.append(f"%{keyword}%")
        sql += " ORDER BY modified_at DESC LIMIT ?"
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # tasks
    # ------------------------------------------------------------------
    def add_task(self, kind: str, chat_id: str = "", detail: str = "") -> int:
        now = time.time()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO tasks(kind, chat_id, status, detail, created_at, updated_at)
                VALUES(?, ?, 'running', ?, ?, ?)
                """,
                (kind, chat_id, detail, now, now),
            )
            return int(cur.lastrowid)

    def update_task(self, task_id: int, status: str, detail: str = "") -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE tasks SET status = ?, detail = ?, updated_at = ? WHERE id = ?",
                (status, detail, time.time(), task_id),
            )

    def list_tasks(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]


_storage: Optional[Storage] = None


def get_storage() -> Storage:
    """Return the process-wide storage instance."""
    global _storage
    if _storage is None:
        _storage = Storage()
    return _storage
