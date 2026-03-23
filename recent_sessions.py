import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone


_DB_LOCK = threading.Lock()


def initialize_storage(db_path):
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS recent_sessions (
                user_id INTEGER NOT NULL,
                session_id TEXT NOT NULL,
                client_name TEXT NOT NULL,
                client_header TEXT NOT NULL,
                client_date TEXT NOT NULL,
                is_persistent INTEGER NOT NULL DEFAULT 0,
                payload_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (user_id, session_id)
            )
            """
        )
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(recent_sessions)").fetchall()}
        if "is_persistent" not in columns:
            conn.execute("ALTER TABLE recent_sessions ADD COLUMN is_persistent INTEGER NOT NULL DEFAULT 0")
        conn.commit()


def list_recent_sessions(db_path, user_id, limit=10):
    with _DB_LOCK, _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT session_id, client_name, client_header, client_date, is_persistent, payload_json, updated_at
            FROM recent_sessions
            WHERE user_id = ?
            ORDER BY is_persistent DESC, updated_at DESC
            LIMIT ?
            """,
            (user_id, limit),
        ).fetchall()

    sessions = []
    for row in rows:
        payload = json.loads(row["payload_json"])
        sessions.append(
            {
                "session_id": row["session_id"],
                "client_name": row["client_name"],
                "client_header": row["client_header"],
                "client_date": row["client_date"],
                "is_persistent": bool(row["is_persistent"]),
                "product_count": len(payload.get("custom_order", [])),
                "updated_at": row["updated_at"],
            }
        )
    return sessions


def get_recent_session(db_path, user_id, session_id):
    with _DB_LOCK, _connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT session_id, client_name, client_header, client_date, is_persistent, payload_json, updated_at
            FROM recent_sessions
            WHERE user_id = ? AND session_id = ?
            """,
            (user_id, session_id),
        ).fetchone()

    if row is None:
        return None

    return {
        "session_id": row["session_id"],
        "client_name": row["client_name"],
        "client_header": row["client_header"],
        "client_date": row["client_date"],
        "is_persistent": bool(row["is_persistent"]),
        "payload": json.loads(row["payload_json"]),
        "updated_at": row["updated_at"],
    }


def save_recent_session(db_path, user_id, payload, limit=10, persistent_limit=3):
    session_id = uuid.uuid4().hex
    updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    client_name = payload.get("client_name", "")
    client_header = payload.get("client_header", "")
    client_date = payload.get("client_date", "")
    is_persistent = bool(payload.get("is_persistent", False))
    payload_json = json.dumps(payload, ensure_ascii=False)

    with _DB_LOCK, _connect(db_path) as conn:
        if is_persistent:
            _assert_persistent_capacity(conn, user_id, persistent_limit)
        conn.execute(
            """
            INSERT INTO recent_sessions (
                user_id, session_id, client_name, client_header, client_date, is_persistent, payload_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (user_id, session_id, client_name, client_header, client_date, int(is_persistent), payload_json, updated_at),
        )
        _prune_sessions(conn, user_id, limit, persistent_limit)
        conn.commit()

    return session_id


def set_session_persistent(db_path, user_id, session_id, is_persistent, limit=10, persistent_limit=3):
    updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    with _DB_LOCK, _connect(db_path) as conn:
        existing = conn.execute(
            """
            SELECT session_id
            FROM recent_sessions
            WHERE user_id = ? AND session_id = ?
            """,
            (user_id, session_id),
        ).fetchone()
        if existing is None:
            return False

        if is_persistent:
            _assert_persistent_capacity(conn, user_id, persistent_limit, exclude_session_id=session_id)

        conn.execute(
            """
            UPDATE recent_sessions
            SET is_persistent = ?, updated_at = ?
            WHERE user_id = ? AND session_id = ?
            """,
            (int(bool(is_persistent)), updated_at, user_id, session_id),
        )
        _prune_sessions(conn, user_id, limit, persistent_limit)
        conn.commit()

    return True


def _assert_persistent_capacity(conn, user_id, persistent_limit, exclude_session_id=None):
    params = [user_id]
    query = """
        SELECT COUNT(*) AS total
        FROM recent_sessions
        WHERE user_id = ? AND is_persistent = 1
    """
    if exclude_session_id is not None:
        query += " AND session_id != ?"
        params.append(exclude_session_id)

    row = conn.execute(query, tuple(params)).fetchone()
    if row["total"] >= persistent_limit:
        raise ValueError(f"Puoi mantenere al massimo {persistent_limit} cataloghi salvati.")


def _prune_sessions(conn, user_id, limit, persistent_limit):
    pinned_rows = conn.execute(
        """
        SELECT session_id
        FROM recent_sessions
        WHERE user_id = ? AND is_persistent = 1
        ORDER BY updated_at DESC
        LIMIT ?
        """,
        (user_id, persistent_limit),
    ).fetchall()
    pinned_ids = [row["session_id"] for row in pinned_rows]

    remaining_slots = max(limit - len(pinned_ids), 0)
    recent_rows = conn.execute(
        """
        SELECT session_id
        FROM recent_sessions
        WHERE user_id = ? AND is_persistent = 0
        ORDER BY updated_at DESC
        LIMIT ?
        """,
        (user_id, remaining_slots),
    ).fetchall()
    recent_ids = [row["session_id"] for row in recent_rows]

    keep_ids = pinned_ids + recent_ids
    if keep_ids:
        placeholders = ",".join("?" for _ in keep_ids)
        conn.execute(
            f"DELETE FROM recent_sessions WHERE user_id = ? AND session_id NOT IN ({placeholders})",
            (user_id, *keep_ids),
        )
    else:
        conn.execute("DELETE FROM recent_sessions WHERE user_id = ?", (user_id,))


def _connect(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn