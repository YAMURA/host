"""
SQLite persistence layer.

Tables
------
users(user_id, username, status, requested_at)
    status: 'pending' | 'approved' | 'blocked'

scripts(id, user_id, name, filename, path, language, status, pid, created_at)
    status: 'stopped' | 'running' | 'crashed'
"""
import sqlite3
import time
from contextlib import contextmanager

from config import DB_PATH


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(owner_id: int):
    with get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id     INTEGER PRIMARY KEY,
                username    TEXT,
                status      TEXT NOT NULL DEFAULT 'pending',
                requested_at REAL NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS scripts (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL,
                name        TEXT NOT NULL,
                filename    TEXT NOT NULL,
                path        TEXT NOT NULL,
                language    TEXT NOT NULL,
                status      TEXT NOT NULL DEFAULT 'stopped',
                pid         INTEGER,
                created_at  REAL NOT NULL,
                UNIQUE(user_id, name)
            )
        """)
        # Auto-approve the owner as admin
        conn.execute("""
            INSERT INTO users (user_id, username, status, requested_at)
            VALUES (?, 'owner', 'approved', ?)
            ON CONFLICT(user_id) DO UPDATE SET status='approved'
        """, (owner_id, time.time()))


# ---------- Users ----------

def register_user_if_new(user_id: int, username: str):
    with get_conn() as conn:
        conn.execute("""
            INSERT OR IGNORE INTO users (user_id, username, status, requested_at)
            VALUES (?, ?, 'pending', ?)
        """, (user_id, username or "", time.time()))


def get_user_status(user_id: int) -> str | None:
    with get_conn() as conn:
        row = conn.execute("SELECT status FROM users WHERE user_id=?", (user_id,)).fetchone()
        return row["status"] if row else None


def is_approved(user_id: int) -> bool:
    return get_user_status(user_id) == "approved"


def set_user_status(user_id: int, status: str):
    with get_conn() as conn:
        conn.execute("UPDATE users SET status=? WHERE user_id=?", (status, user_id))


def list_users(status: str | None = None):
    with get_conn() as conn:
        if status:
            rows = conn.execute("SELECT * FROM users WHERE status=? ORDER BY requested_at", (status,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM users ORDER BY requested_at").fetchall()
        return [dict(r) for r in rows]


# ---------- Scripts ----------

def add_script(user_id: int, name: str, filename: str, path: str, language: str) -> int:
    with get_conn() as conn:
        cur = conn.execute("""
            INSERT INTO scripts (user_id, name, filename, path, language, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'stopped', ?)
        """, (user_id, name, filename, path, language, time.time()))
        return cur.lastrowid


def get_script(user_id: int, name: str):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM scripts WHERE user_id=? AND name=?", (user_id, name)).fetchone()
        return dict(row) if row else None


def get_script_by_id(script_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM scripts WHERE id=?", (script_id,)).fetchone()
        return dict(row) if row else None


def get_scripts_by_user(user_id: int):
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM scripts WHERE user_id=? ORDER BY created_at", (user_id,)).fetchall()
        return [dict(r) for r in rows]


def count_scripts_by_user(user_id: int) -> int:
    with get_conn() as conn:
        row = conn.execute("SELECT COUNT(*) c FROM scripts WHERE user_id=?", (user_id,)).fetchone()
        return row["c"]


def update_script_status(script_id: int, status: str, pid: int | None = None):
    with get_conn() as conn:
        conn.execute("UPDATE scripts SET status=?, pid=? WHERE id=?", (status, pid, script_id))


def delete_script(script_id: int):
    with get_conn() as conn:
        conn.execute("DELETE FROM scripts WHERE id=?", (script_id,))


def get_all_running_scripts():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM scripts WHERE status='running'").fetchall()
        return [dict(r) for r in rows]


def get_all_scripts():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM scripts").fetchall()
        return [dict(r) for r in rows]
