"""
SQLite-backed job queue.

Schema:
  id TEXT PRIMARY KEY
  status TEXT         — pending | running | done | failed
  created_at REAL
  from_addr TEXT
  subject TEXT
  task_json TEXT      — JSON-serialised TaskRequest
  result_json TEXT    — JSON result (on success)
  error TEXT          — error message (on failure)
  updated_at REAL
"""
import json
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import asdict

import config


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(config.DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id         TEXT PRIMARY KEY,
                status     TEXT NOT NULL DEFAULT 'pending',
                created_at REAL NOT NULL,
                from_addr  TEXT NOT NULL,
                subject    TEXT NOT NULL,
                task_json  TEXT NOT NULL,
                result_json TEXT,
                error      TEXT,
                updated_at REAL NOT NULL
            )
        """)
        conn.commit()


def enqueue(task) -> str:
    """Persist a TaskRequest and return its job_id."""
    now = time.time()
    task_json = json.dumps(asdict(task))
    with _conn() as conn:
        conn.execute(
            """INSERT INTO jobs (id, status, created_at, from_addr, subject, task_json, updated_at)
               VALUES (?,?,?,?,?,?,?)""",
            (task.job_id, "pending", now, task.from_addr, task.subject, task_json, now),
        )
        conn.commit()
    return task.job_id


def dequeue_one() -> dict | None:
    """Atomically claim the oldest pending job; returns raw row dict or None."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM jobs WHERE status='pending' ORDER BY created_at ASC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        conn.execute(
            "UPDATE jobs SET status='running', updated_at=? WHERE id=?",
            (time.time(), row["id"]),
        )
        conn.commit()
        return dict(row)


def mark_done(job_id: str, result: dict) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE jobs SET status='done', result_json=?, updated_at=? WHERE id=?",
            (json.dumps(result), time.time(), job_id),
        )
        conn.commit()


def mark_failed(job_id: str, error: str) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE jobs SET status='failed', error=?, updated_at=? WHERE id=?",
            (error, time.time(), job_id),
        )
        conn.commit()


def get_job(job_id: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row) if row else None


def list_jobs(limit: int = 50) -> list[dict]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]
