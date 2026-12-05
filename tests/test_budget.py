"""Hard monthly cap: the platform job writes /data/verbrauch-status.json (month, costs so far, prices,
margin); the app adds its own ki_aufrufe since that stand and refuses new calls once the cap is reached."""
import json

import pytest

from solvengine_ki import budget, store

STATUS = {
    "monat": "2026-12", "stand": "2026-12-10", "kosten_eur": 40.0, "anbieter_eur": 40.0, "budget_eur": 60,
    "marge": 0.0, "prozent": 67, "konten": 10, "modelle": [], "gruppen": [],
    "preise": {"stand": "2026-12-04", "usd_eur": 1.0, "modelle": {
        "opus": {"input": 10, "cache_write": 12.5, "cache_read": 1, "output": 50},
        "haiku": {"input": 1, "cache_write": 1.25, "cache_read": 0.1, "output": 5}}},
}


@pytest.fixture
def status_file(tmp_path):
    f = tmp_path / "verbrauch-status.json"
    f.write_text(json.dumps(STATUS))
    return f


@pytest.fixture
def db():
    return store.connect(sqlite_path=":memory:")


def _row(db, ts, model, usage, test=0):
    store.record(db, ts=ts, app="a", quelle="chat", model=model, usage=usage, latenz_ms=1, fehler=None, test=test)


def test_month_costs_add_own_usage_since_the_platform_stand(db, status_file):
    _row(db, "2026-12-09T10:00:00Z", "opus", {"input": 1_000_000})          # before stand: already counted
    _row(db, "2026-12-11T10:00:00Z", "opus", {"input": 1_000_000})          # 10 EUR
    _row(db, "2026-12-12T10:00:00Z", "haiku", {"input": 2_000_000})         # 2 EUR
    _row(db, "2026-12-13T10:00:00Z", "opus", {"input": 9_000_000}, test=1)  # E2E: not counted
    assert budget.monatskosten(db, status_file, now="2026-12-15T08:00:00Z") == pytest.approx(52.0)


def test_blocked_only_when_cap_reached_in_the_status_month(db, status_file):
    assert budget.gesperrt(db, 120.0, status_file, now="2026-12-15T08:00:00Z") is None
    _row(db, "2026-12-11T10:00:00Z", "opus", {"input": 8_000_000})          # 80 EUR → 120 = cap
    msg = budget.gesperrt(db, 120.0, status_file, now="2026-12-15T08:00:00Z")
    assert msg and "Monatsbudget" in msg
    # new month without a fresh status file: no block, the platform job catches up
    assert budget.gesperrt(db, 120.0, status_file, now="2027-01-02T08:00:00Z") is None


def test_no_cap_or_no_status_file_means_no_block(db, status_file):
    assert budget.gesperrt(db, 0, status_file, now="2026-12-15T08:00:00Z") is None
    status_file.unlink()
    assert budget.gesperrt(db, 1.0, status_file, now="2026-12-15T08:00:00Z") is None
    assert budget.monatskosten(db, status_file, now="2026-12-15T08:00:00Z") is None


def test_unknown_model_counts_zero_and_margin_applies(db, status_file):
    status_file.write_text(json.dumps(dict(STATUS, marge=0.5)))
    _row(db, "2026-12-11T10:00:00Z", "fremd", {"input": 1_000_000})
    _row(db, "2026-12-11T11:00:00Z", "opus", {"input": 1_000_000})          # 10 × 1.5 = 15
    assert budget.monatskosten(db, status_file, now="2026-12-15T08:00:00Z") == pytest.approx(55.0)


def test_broken_status_file_is_ignored(db, status_file):
    status_file.write_text("{kaputt")
    assert budget.gesperrt(db, 1.0, status_file, now="2026-12-15T08:00:00Z") is None


def test_gateway_refusal_for_an_exhausted_budget_is_recognised():
    # LiteLLM answers 400 {"error": {"message": "Budget has been exceeded! Current cost: …", "type": "budget_exceeded"}}
    assert budget.gateway_erschoepft(RuntimeError("Error code: 400 - {'error': {'message': 'Budget has been exceeded! "
                                                  "Current cost: 10.2, Max budget: 10.0', 'type': 'budget_exceeded'}}"))
    assert budget.gateway_erschoepft(RuntimeError("ExceededBudget: key over max_budget"))
    assert not budget.gateway_erschoepft(RuntimeError("Error code: 429 - rate limit"))
    assert not budget.gateway_erschoepft(ValueError("Verbindung weg"))
    # Other errors that merely mention a budget are NOT the cap (users would see the lock text for a config bug)
    assert not budget.gateway_erschoepft(RuntimeError("Error code: 400 - thinking.budget_tokens is not supported"))
    assert not budget.gateway_erschoepft(ValueError("AI_MONTHLY_BUDGET_EUR muss eine Zahl sein"))
