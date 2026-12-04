"""ki_aufrufe: one table shape for every app and for the n8n sub-workflow; SQLite locally, Postgres on the
platform (DATABASE_URL). Schema is created idempotently at connect (platform contract: migrations at start)."""
import json

from solvengine_ki import store


def test_connect_sqlite_creates_the_table_and_record_writes_a_row():
    db = store.connect(sqlite_path=":memory:")
    store.record(db, ts="2026-12-04T10:00:00Z", app="reprochat", quelle="chat", model="m",
                 usage={"input": 1, "cache_write": 2, "cache_read": 3, "output": 4}, latenz_ms=12, fehler=None, test=False)
    row = dict(db.execute("SELECT * FROM ki_aufrufe").fetchone())
    assert row["app"] == "reprochat" and row["test"] == 0 and json.loads(row["usage"]) == {
        "input": 1, "cache_write": 2, "cache_read": 3, "output": 4}
    store.connect(sqlite_path=":memory:")  # second connect: idempotent schema


def test_sqlite_file_path_and_wal(tmp_path):
    db = store.connect(sqlite_path=tmp_path / "ki.sqlite")
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_postgres_store_translates_placeholders_and_serial(monkeypatch):
    executed = []

    class Cur:
        def __init__(self):
            self.rowcount = 1

        def execute(self, sql, params=()):
            executed.append((sql, params))

        def fetchone(self):
            return {"id": 1}

        def fetchall(self):
            return []

    class Conn:
        def cursor(self, row_factory=None):
            return Cur()

        def commit(self):
            executed.append(("commit", ()))

    monkeypatch.setattr(store.psycopg, "connect", lambda url, autocommit=False: Conn())
    db = store.connect(database_url="postgresql://u:p@db/x")
    assert any("BIGSERIAL PRIMARY KEY" in sql for sql, _ in executed)
    store.record(db, ts="t", app="a", quelle="q", model="m", usage={}, latenz_ms=0, fehler=None, test=True)
    sql, params = [e for e in executed if "INSERT INTO ki_aufrufe" in e[0]][0]
    assert "%s" in sql and "?" not in sql and params[-1] == 1


def test_connect_without_target_returns_none():
    assert store.connect() is None
