# Changelog

## v0.1.0 — 2026-12-04

- `KI`: ein Client (bedrock | anthropic) mit `stream()`, `create()`, `parse()`; jeder Aufruf → `ki_aufrufe`
  (app, quelle, model, usage, latenz_ms, fehler, test). Server-side-Fallback auf der direkten API.
- `store`: Tabelle `ki_aufrufe` für SQLite und Postgres, idempotentes Schema.
- `budget.gesperrt()`: harte Monatsobergrenze aus `/data/verbrauch-status.json` + eigenen Aufrufen.
