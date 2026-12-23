"""Plattform-Regel: Ein abgefangener Fehler, bei dem der Aufrufer statt eines Ergebnisses einen Rückfall oder eine
geschluckte Ausnahme bekommt, steht auf ERROR im Log (ohne Prompt, Antwort, Schlüssel), damit Sentrys
Logging-Integration ihn sieht. Wird die Ausnahme an die App weitergereicht, loggt das Modul nichts zusätzlich."""
import json
import logging

import pytest

from solvengine_ki import KI, budget, store

from test_client import FakeStream, Notes, fake_client, message, tool_response
from test_budget import STATUS, _row

GEHEIM = "streng-geheimer-prompt-inhalt"


@pytest.fixture
def db():
    return store.connect(sqlite_path=":memory:")


def ki_with(db, client, provider="bedrock"):
    return KI(provider=provider, app="reprochat", store=db, client=client, fast_model="haiku-id")


def errors(caplog):
    return [r for r in caplog.records if r.levelno >= logging.ERROR]


# --- Ausnahmen gehen an die App: kein zusätzlicher Log (keine Doppelmeldung) ------------------------------
def test_create_failure_reaches_the_app_without_extra_log(db, caplog):
    ki = ki_with(db, fake_client(message()))
    ki.client.messages.create = lambda **kw: (_ for _ in ()).throw(TimeoutError("Zeitüberschreitung"))
    with caplog.at_level("DEBUG"), pytest.raises(TimeoutError):
        ki.create(quelle="q", model="m", messages=[{"role": "user", "content": GEHEIM}])
    assert errors(caplog) == [] and GEHEIM not in caplog.text


def test_parse_failure_reaches_the_app_without_extra_log(db, caplog):
    ki = ki_with(db, fake_client(tool_response({"title": 1})))     # ungültige Antwort (Schema)
    with caplog.at_level("DEBUG"), pytest.raises(Exception):
        ki.parse(Notes, GEHEIM, quelle="q")
    assert errors(caplog) == [] and GEHEIM not in caplog.text


def test_stream_failure_reaches_the_app_without_extra_log(db, caplog):
    ki = ki_with(db, fake_client(message(), fail=ConnectionError("Gateway weg")))
    with caplog.at_level("DEBUG"), pytest.raises(ConnectionError):
        with ki.stream(quelle="q", model="m", messages=[]) as s:
            list(s)
    assert errors(caplog) == []


# --- geschluckte Ausnahmen: ERROR ----------------------------------------------------------------------
def test_recording_failure_is_logged_as_error_and_never_breaks_the_call(db, monkeypatch, caplog):
    ki = ki_with(db, fake_client(message()))
    monkeypatch.setattr(store, "record", lambda *a, **k: (_ for _ in ()).throw(RuntimeError(f"db weg {GEHEIM}")))
    with caplog.at_level("INFO"):
        assert ki.create(quelle="q", model="m", messages=[]).stop_reason == "end_turn"
    (rec,) = errors(caplog)
    assert "RuntimeError" in rec.getMessage() and GEHEIM not in caplog.text


class BrokenEnd(FakeStream):
    def get_final_message(self):
        raise ConnectionError(f"Stream vorzeitig beendet {GEHEIM}")


def test_stream_that_ends_early_is_logged_as_error(db, caplog):
    client = fake_client(message())
    client.messages.stream = lambda **kw: BrokenEnd(message())
    ki = ki_with(db, client)
    with caplog.at_level("INFO"):
        with ki.stream(quelle="chat", model="m", messages=[]) as s:
            list(s)
    (rec,) = errors(caplog)
    assert "ConnectionError" in rec.getMessage() and GEHEIM not in caplog.text
    (row,) = db.execute("SELECT fehler FROM ki_aufrufe").fetchall()
    assert row["fehler"].startswith("ConnectionError")        # Eintrag in ki_aufrufe bleibt


# --- Budget: Sperre ---------------------------------------------------------------------------------------
@pytest.fixture
def status_file(tmp_path):
    f = tmp_path / "verbrauch-status.json"
    f.write_text(json.dumps(STATUS))
    return f


def test_unreadable_status_file_is_logged_as_error_because_the_cap_would_not_hold(db, status_file, caplog):
    status_file.write_text("{kaputt")
    with caplog.at_level("INFO"):
        assert budget.gesperrt(db, 1.0, status_file, now="2026-12-15T08:00:00Z") is None
    (rec,) = errors(caplog)
    assert "verbrauch-status" in rec.getMessage() and "kaputt" not in caplog.text


def test_missing_status_file_is_normal_and_silent(db, status_file, caplog):
    status_file.unlink()
    with caplog.at_level("DEBUG"):
        assert budget.gesperrt(db, 1.0, status_file, now="2026-12-15T08:00:00Z") is None
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


def test_exhausted_budget_is_a_warning_not_an_error(db, status_file, caplog):
    _row(db, "2026-12-11T10:00:00Z", "opus", {"input": 8_000_000})
    with caplog.at_level("DEBUG"):
        assert budget.gesperrt(db, 120.0, status_file, now="2026-12-15T08:00:00Z")
    (rec,) = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert rec.levelno == logging.WARNING and "budget" in rec.getMessage().lower()


def test_gateway_budget_refusal_is_a_warning_other_errors_are_not_logged(caplog):
    with caplog.at_level("DEBUG"):
        assert budget.gateway_erschoepft(RuntimeError("400 budget_exceeded Budget has been exceeded"))
        assert not budget.gateway_erschoepft(RuntimeError("429 rate limit"))
    recs = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(recs) == 1 and recs[0].levelno == logging.WARNING


def test_cap_not_reached_logs_nothing(db, status_file, caplog):
    with caplog.at_level("DEBUG"):
        assert budget.gesperrt(db, 120.0, status_file, now="2026-12-15T08:00:00Z") is None
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
