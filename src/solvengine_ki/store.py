"""ki_aufrufe — one table for every KI call of an app (and for the n8n sub-workflow „KI-Aufruf“).

The platform job (solvengine-platform: infra/verbrauch.sh) reads it read-only, prices the tokens and
sends budget mails and the monthly report; `quelle` becomes the report's grouping. SQLite locally,
Postgres on the platform (DATABASE_URL of the customer). Schema is created idempotently at connect.
Columns: ts (UTC ISO 8601 text, comparable as text), app, quelle, model, usage (JSON with input,
cache_write, cache_read, output), latenz_ms, fehler, test (1 = E2E test user, not billed).
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

SCHEMA = """
CREATE TABLE IF NOT EXISTS ki_aufrufe (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,
  app TEXT,
  quelle TEXT,
  model TEXT NOT NULL,
  usage TEXT NOT NULL,
  latenz_ms INTEGER,
  fehler TEXT,
  test INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ki_aufrufe_ts ON ki_aufrufe (ts);
"""


class Store:
    """One API over SQLite and Postgres: execute() with '?' placeholders, rows by column name, commit()."""

    def __init__(self, conn, backend: str):
        self.conn, self.backend = conn, backend

    def execute(self, sql: str, params: tuple = ()):
        if self.backend == "sqlite":
            return self.conn.execute(sql, params)
        cur = self.conn.cursor(row_factory=dict_row)
        cur.execute(sql.replace("?", "%s"), params)
        return cur

    def commit(self) -> None:
        self.conn.commit()


def connect(database_url: str | None = None, sqlite_path: Path | str | None = None) -> Store | None:
    """DATABASE_URL → Postgres of the customer; otherwise an SQLite file (or ':memory:'); neither → None
    (calls work, nothing is recorded — local experiments)."""
    if database_url:
        conn = psycopg.connect(database_url, autocommit=False)
        st = Store(conn, "postgres")
        for stmt in SCHEMA.replace("INTEGER PRIMARY KEY", "BIGSERIAL PRIMARY KEY").split(";"):
            if stmt.strip():
                st.execute(stmt)
        st.commit()
        return st
    if sqlite_path is None:
        return None
    db = sqlite3.connect(str(sqlite_path), check_same_thread=False, timeout=10)
    db.row_factory = sqlite3.Row
    if str(sqlite_path) != ":memory:":
        db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    return Store(db, "sqlite")


def record(db: Store, *, ts: str, app: str, quelle: str, model: str, usage: dict, latenz_ms: int,
           fehler: str | None, test: bool | int) -> None:
    db.execute(
        "INSERT INTO ki_aufrufe (ts, app, quelle, model, usage, latenz_ms, fehler, test) VALUES (?,?,?,?,?,?,?,?)",
        (ts, app, quelle, model, json.dumps(usage), latenz_ms, fehler, int(bool(test))),
    )
    db.commit()
