# Changelog

## v0.2.1 — 2026-12-05

- `budget.gateway_erschoepft()` erkennt nur noch die echte Budget-Ablehnung des Gateways (`budget_exceeded`,
  „Budget has been exceeded“, `ExceededBudget`). Vorher genügte das Wort „budget“ in jeder Fehlermeldung, ein
  abgelehnter `budget_tokens`-Parameter hätte den Nutzern den Sperrtext gezeigt.

## v0.2.0 — 2026-12-05

- `AI_PROVIDER=litellm`: Aufrufe über das KI-Gateway der Plattform (LiteLLM, Anthropic-kompatibel) mit dem
  Kundenschlüssel `LITELLM_API_KEY` (`LITELLM_BASE_URL`, Standard `http://litellm:4000`). `quelle` und `test`
  gehen als Header `x-litellm-spend-logs-metadata` in die Spend-Logs; `parse()` nutzt dort wie auf Bedrock den
  erzwungenen Tool-Aufruf. Kein Fallback-Beta über das Gateway.
- `budget.gateway_erschoepft(exc)`: erkennt die Ablehnung des Gateways bei erschöpftem Monatsbudget.

## v0.1.0 — 2026-12-04

- `KI`: ein Client (bedrock | anthropic) mit `stream()`, `create()`, `parse()`; jeder Aufruf → `ki_aufrufe`
  (app, quelle, model, usage, latenz_ms, fehler, test). Server-side-Fallback auf der direkten API.
- `store`: Tabelle `ki_aufrufe` für SQLite und Postgres, idempotentes Schema.
- `budget.gesperrt()`: harte Monatsobergrenze aus `/data/verbrauch-status.json` + eigenen Aufrufen.
