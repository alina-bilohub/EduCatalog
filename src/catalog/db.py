"""Робота з SQLite: з'єднання, транзакції, міграції."""
from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from flask import current_app, g


def connect(path: str | Path) -> sqlite3.Connection:
    # isolation_level=None: транзакціями керуємо явно (BEGIN IMMEDIATE ... COMMIT)
    conn = sqlite3.connect(str(path), timeout=15, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


@contextmanager
def tx(db: sqlite3.Connection):
    """Транзакція з негайним блокуванням запису: усуває гонки «прочитав-записав»."""
    db.execute("BEGIN IMMEDIATE")
    try:
        yield db
    except BaseException:
        db.execute("ROLLBACK")
        raise
    else:
        db.execute("COMMIT")


def migrate(conn: sqlite3.Connection, directory: str | Path) -> list[str]:
    """Застосовує міграції NNN_*.sql, яких ще немає у schema_migrations."""
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
    done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    applied: list[str] = []
    for path in sorted(Path(directory).glob("[0-9][0-9][0-9]_*.sql")):
        version = path.stem
        if version in done:
            continue
        if not re.fullmatch(r"\d{3}_[a-z0-9_]+", version):
            raise ValueError(f"Некоректне ім'я міграції: {path.name}")
        sql = path.read_text(encoding="utf-8")
        conn.executescript(
            "BEGIN;\n" + sql + f"\nINSERT INTO schema_migrations VALUES ('{version}', strftime('%Y-%m-%dT%H:%M:%SZ','now'));\nCOMMIT;"
        )
        applied.append(version)
    return applied
