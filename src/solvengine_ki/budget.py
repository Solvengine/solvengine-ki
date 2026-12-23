"""Hard monthly cap, the same in every app.

The platform job writes /data/verbrauch-status.json once a day (month, costs so far incl. margin, the
prices it used, its stand date). The app adds its own ki_aufrufe since that stand with the same prices
and refuses new calls once cap_eur is reached. The platform stays authoritative, the app reacts at once.
No status file, another month, or cap 0 → no block (the platform job catches up and mails).
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from .store import Store

log = logging.getLogger("solvengine_ki")

def gateway_erschoepft(exc: BaseException) -> bool:
    """True if the platform gateway (AI_PROVIDER=litellm) refused the call because the customer's hard monthly
    budget is exhausted (LiteLLM: 400 budget_exceeded / "Budget has been exceeded" / ExceededBudget). Show
    GESPERRT_TEXT then. Deliberately narrow: other errors that merely mention a budget (e.g. a rejected
    thinking.budget_tokens parameter) are real errors and must surface as such."""
    text = str(exc).lower()
    erschoepft = any(m in text for m in ("budget_exceeded", "budget has been exceeded", "exceededbudget"))
    if erschoepft:
        # WARNING, nicht ERROR: erwartete, gewollte Sperre; Schwellenmails kommen vom Verbrauchsdienst der Plattform
        log.warning("ki budget: Gateway lehnt wegen erschöpftem Monatsbudget ab")
    return erschoepft


GESPERRT_TEXT = ("Das monatliche KI-Budget ist ausgeschöpft (Monatsbudget erreicht). "
                 "Ab dem 1. des nächsten Monats geht es weiter; bei Fragen wenden Sie sich an Ihren Ansprechpartner.")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def status(path: Path | str) -> dict | None:
    try:
        s = json.loads(Path(path).read_text())
    except FileNotFoundError:
        return None  # kein Status (lokal, neuer Kunde): keine Sperre, die Plattform holt nach
    except (OSError, ValueError) as e:
        s = None
        reason = type(e).__name__
    else:
        reason = "unerwartetes Format"
    if isinstance(s, dict) and "monat" in s and "preise" in s:
        return s
    # ERROR: die harte Monatsobergrenze der App greift in diesem Zustand nicht (Fail-open), nie den Inhalt loggen
    log.error("ki budget: verbrauch-status.json unlesbar (%s), Monatssperre der App ist unwirksam", reason)
    return None


def _kosten(usage: dict, preis: dict | None) -> float:
    if not preis:
        return 0.0
    return sum(float(usage.get(k, 0) or 0) * float(preis.get(k, 0) or 0) for k in
               ("input", "cache_write", "cache_read", "output")) / 1_000_000


def eigene_kosten(db: Store, st: dict, seit: str) -> float:
    """EUR of the app's own recorded calls since the platform stand (incl. margin), test rows excluded."""
    preise = st.get("preise", {}).get("modelle", {})
    kurs = float(st.get("preise", {}).get("usd_eur", 1.0))
    marge = float(st.get("marge", 0) or 0)
    usd = 0.0
    for row in db.execute("SELECT model, usage FROM ki_aufrufe WHERE ts >= ? AND COALESCE(test, 0) = 0", (seit,)).fetchall():
        try:
            usage = json.loads(row["usage"] or "{}")
        except ValueError:
            continue
        usd += _kosten(usage, preise.get(row["model"]))
    return usd * kurs * (1 + marge)


def monatskosten(db: Store, status_path: Path | str, now: str | None = None) -> float | None:
    """Costs of the current month: platform figure + own calls since its stand. None if no usable status."""
    now = now or _now()
    st = status(status_path)
    if st is None or st.get("monat") != now[:7]:
        return None
    return float(st.get("kosten_eur", 0) or 0) + eigene_kosten(db, st, str(st.get("stand", f"{now[:7]}-01")))


def gesperrt(db: Store | None, cap_eur: float, status_path: Path | str, now: str | None = None) -> str | None:
    """Message for the user if the cap is reached, else None."""
    if not cap_eur or cap_eur <= 0 or db is None:
        return None
    kosten = monatskosten(db, status_path, now)
    if kosten is None or kosten < cap_eur:
        return None
    # WARNING, nicht ERROR: gewollte Sperre, kein Defekt; der Verbrauchsdienst mailt die Schwellen bereits
    log.warning("ki budget: Monatsbudget der App erreicht, Aufruf wird abgelehnt")
    return GESPERRT_TEXT
