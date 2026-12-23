# Changelog

## v0.2.2 — 2026-12-23

- Fehlerregel: Ein abgefangener Fehler, bei dem der Aufrufer statt eines Ergebnisses einen Rückfall oder eine
  geschluckte Ausnahme bekommt, steht auf Stufe ERROR im Log (Logger `solvengine_ki`), damit Sentrys
  Logging-Integration ein Ereignis daraus macht — ohne Prompt, Antwort, Schlüssel, nur Fehlertyp.
  Neu auf ERROR: Aufruf konnte nicht in `ki_aufrufe` protokolliert werden (vorher WARNING), Stream endete ohne
  Endnachricht, `verbrauch-status.json` unlesbar oder fehlerhaft (Monatssperre der App wäre wirkungslos; fehlende
  Datei bleibt still). Neu auf WARNING: Monatsbudget erreicht (`budget.gesperrt()`, Gateway-Ablehnung in
  `gateway_erschoepft()`), weil gewollt und der Verbrauchsdienst bereits Schwellenmails sendet.
- Unverändert: Fehler von `create()`, `parse()` und `stream()` (Gateway nicht erreichbar, Zeitüberschreitung,
  ungültige Antwort) werden weiterhin an die App weitergereicht und in `ki_aufrufe.fehler` vermerkt; das Modul
  loggt sie nicht zusätzlich (keine Doppelmeldung, die App sieht die Ausnahme selbst).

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
