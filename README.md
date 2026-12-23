# solvengine-ki

KI-Modul der Solvengine-Plattform. **Ein Client für alle Apps**, der Anbieter ist Konfiguration, und
**jeder Aufruf landet mit Herkunft und Tokens in der Tabelle `ki_aufrufe`** der Kunden-Datenbank.
Von dort rechnet die Plattform ab (`solvengine-platform`: `infra/verbrauch.sh`, Preistabelle,
Budget-Mails, Monatsbericht je `quelle`). Die App gibt nur noch mit, **woher** ein Aufruf kommt.

```python
from solvengine_ki import KI, budget

ki = KI.from_env()   # AI_PROVIDER, KI_APP, LLM_FAST_MODEL, DATABASE_URL (oder KI_SQLITE); litellm: LITELLM_API_KEY

with ki.stream(quelle="chat", model=MODEL, messages=msgs, max_tokens=16000, **params) as s:
    for event in s: ...
    final = s.get_final_message()          # → Zeile in ki_aufrufe (app, quelle, model, tokens, latenz)

verdicts = ki.parse(Schema, prompt, system, quelle="literatur-screening")   # schnelles Modell (LLM_FAST_MODEL)
r = ki.create(quelle="titel", model=MODEL, messages=msgs, max_tokens=200)

if msg := budget.gesperrt(ki.store, cap_eur=AI_MONTHLY_CAP_EUR, status_path="/data/verbrauch-status.json"):
    ...  # Monatsbudget erreicht: Frage ablehnen, msg anzeigen
```

| | |
|---|---|
| Anbieter | `AI_PROVIDER=litellm` (**Plattform-Standard**: KI-Gateway der Plattform mit Kundenschlüssel, hartes Monatsbudget, Anbieter dahinter austauschbar), `bedrock` (AWS Bedrock, EU-Inference-Profil, direkt) oder `anthropic` (direkte API). Wechsel = ENV, keine App-Änderung. Direkte API: Server-side-Fallback für Claude-5-Modelle automatisch |
| Gateway | `quelle` und `test` gehen als Header `x-litellm-spend-logs-metadata` in die Spend-Logs des Gateways; die Plattform rechnet dann **aus den Spend-Logs** ab (Sicht `ki_aufrufe_litellm`), `ki_aufrufe` der App bleibt für Latenz, Fehler und `budget.gesperrt()`. Lehnt das Gateway wegen erschöpftem Budget ab: `budget.gateway_erschoepft(exc)` → `budget.GESPERRT_TEXT` anzeigen |
| Aufzeichnung | `ki_aufrufe(ts, app, quelle, model, usage, latenz_ms, fehler, test)`; `usage` = JSON `{input, cache_write, cache_read, output}`; `test=1` für E2E-Nutzer (wird nicht abgerechnet). SQLite lokal (`KI_SQLITE`), Postgres auf der Plattform (`DATABASE_URL`), ohne beides keine Aufzeichnung |
| Fehler | Aufruf mit `fehler` protokolliert und weitergereicht (kein zusätzlicher Log, die App sieht die Ausnahme); ein Fehler **beim Protokollieren** bricht den Aufruf nie ab, steht aber auf ERROR im Log (Logger `solvengine_ki`, ohne Prompt/Antwort), ebenso ein vorzeitig beendeter Stream und eine unlesbare `verbrauch-status.json`. Erreichtes Monatsbudget: WARNING |
| Budget | `budget.gesperrt(store, cap_eur, status_path)`: Plattform-Stand aus `/data/verbrauch-status.json` + eigene Aufrufe seit dem Stand (gleiche Preise, gleiche Marge) ≥ `cap_eur` → Meldung. Kein Status, anderer Monat, cap 0 → keine Sperre |
| n8n | Der Sub-Workflow „KI-Aufruf“ schreibt dieselbe Tabelle (`quelle` = Workflow-Name); die Plattform-Konfiguration ist für Apps und n8n identisch |

## Umgebung

```
AI_PROVIDER=litellm              # litellm (Plattform) | bedrock | anthropic
LITELLM_API_KEY=sk-…             # Kundenschlüssel, schreibt ki-ctl.sh key <slug> in die Kunden-.env
LITELLM_BASE_URL=http://litellm:4000   # Standard; Gateway hängt in jedem Kundennetz
KI_APP=reprochat                 # Spalte app
LLM_FAST_MODEL=anthropic/claude-haiku-4.5    # Standard für parse(); Gateway-Modellnamen (Bedrock: eu.anthropic.…)
AWS_REGION=eu-central-1          # nur bedrock
DATABASE_URL=postgresql://…      # Plattform: Kunden-DB; lokal stattdessen KI_SQLITE=data/ki.sqlite
AI_MONTHLY_CAP_EUR=120           # harte Obergrenze der App (Plattform-Empfehlung: Inklusivvolumen × 2)
```

## Einbau in eine App

```toml
dependencies = ["solvengine-ki"]
[tool.uv.sources]
solvengine-ki = { git = "https://github.com/Solvengine/solvengine-ki", rev = "v0.2.0" }
```

Regeln: alle LLM-Aufrufe über dieses Modul (sonst fehlen sie in der Abrechnung); `quelle` kurz und stabil
(wird im Monatsbericht gruppiert); `test=True` genau dann, wenn der Aufruf vom E2E-Testnutzer stammt.

## Entwicklung

```bash
uv sync --extra test
uv run pytest -q --cov=solvengine_ki     # CI-Schwelle 85 %
uvx ruff@0.14.5 check src tests
```

TDD wie in allen Solvengine-Repos: Test zuerst. Release: `CHANGELOG.md`, Version in `pyproject.toml`,
Tag `vX.Y.Z`; Apps pinnen den Tag.
