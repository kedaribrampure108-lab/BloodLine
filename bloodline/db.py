"""SQLite database helpers and lifecycle management for BloodLine."""

from __future__ import annotations

import fcntl
import sqlite3
from pathlib import Path
from typing import Any

from flask import Flask, current_app, g


def get_db() -> sqlite3.Connection:
    """Return a per-request SQLite connection with foreign keys enabled."""
    if "db" not in g:
        db_path = Path(current_app.config["DATABASE"])
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(db_path),
            detect_types=sqlite3.PARSE_DECLTYPES,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        conn.execute("PRAGMA journal_mode = WAL;")
        g.db = conn
    return g.db


def close_db(exception: BaseException | None = None) -> None:
    """Close the request-scoped SQLite connection if open."""
    db: sqlite3.Connection | None = g.pop("db", None)
    if db is not None:
        db.close()


def init_db() -> None:
    """Initialize the database tables and indexes from schema.sql."""
    db = get_db()
    schema_path = Path(__file__).resolve().parent / "schema.sql"
    schema_sql = schema_path.read_text(encoding="utf-8")
    db.executescript(schema_sql)
    db.commit()


def ensure_database_ready() -> None:
    """Safely and repeatably initialize SQLite schema under a file lock."""
    db_path = Path(current_app.config["DATABASE"])
    db_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = db_path.with_suffix(f"{db_path.suffix}.init.lock")
    with lock_path.open("w", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            init_db()
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def sync_expired_inventory() -> int:
    """Automatically mark past-expiry stock batches as expired so they never show as available."""
    db = get_db()
    cur = db.execute(
        """
        UPDATE blood_inventory
        SET stock_status = 'expired', updated_at = datetime('now')
        WHERE expiry_date < date('now')
          AND stock_status NOT IN ('expired', 'depleted')
        """
    )
    if cur.rowcount:
        db.commit()
    return int(cur.rowcount)


def log_audit_event(
    actor_user_id: int | None,
    action: str,
    target_type: str = "",
    target_id: Any = "",
    details: str = "",
    ip_address: str = "",
) -> None:
    """Record a security or coordination audit event using parameterized SQL."""
    db = get_db()
    db.execute(
        """
        INSERT INTO audit_logs (actor_user_id, action, target_type, target_id, details, ip_address)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            actor_user_id,
            action,
            target_type,
            str(target_id) if target_id is not None else "",
            details,
            ip_address,
        ),
    )
    db.commit()


def create_notification(
    recipient_user_id: int,
    category: str,
    title: str,
    message: str,
    related_request_id: int | None = None,
) -> int:
    """Create an in-app notification for a specific user."""
    db = get_db()
    cursor = db.execute(
        """
        INSERT INTO notifications (recipient_user_id, category, title, message, related_request_id)
        VALUES (?, ?, ?, ?, ?)
        """,
        (recipient_user_id, category, title, message, related_request_id),
    )
    db.commit()
    return int(cursor.lastrowid)


def init_app(app: Flask) -> None:
    """Register database teardown hooks with the Flask application."""
    app.teardown_appcontext(close_db)
