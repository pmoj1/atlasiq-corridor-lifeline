# Agent command dashboard — 11 December 2026

Replaced the form-led agent page with a dedicated enterprise command workspace in the existing AtlasIQ shell. It uses the current design tokens, amber/teal state palette, compact typography and responsive grid. Original mining jobs, selected-job events and saved assessments remain available under “Mining tool jobs & saved assessments”; their existing DOM IDs and handlers are preserved.

## Functional UI

- Live service telemetry and monitoring/model/record/attempt metrics from authenticated `GET /api/v1/agents/dashboard`.
- Sentinel/Auditor roster based on actual running rows/events, pause/error/unknown/limit states. Worker liveness alone never means a model is working.
- Five source-service cards with cached health, counts, original retrieval time, coverage, scheduler state and actual next-check countdown. Countdowns are time-to-schedule displays, not fabricated progress.
- Selected-run stages, persisted actor/tool trace, response receipts, original evidence ledger and history navigation. Historical runs remain visibly recorded; selecting an older success does not change present model state.
- A balanced20-record candidate list with layer filters, original-source inspection and a budget-gated selected-record investigation control. Candidates are not claimed as model-investigated or operationally confirmed.
- Model/automation settings hidden until requested. Daily limits, restart pause and paid-call behavior remain unchanged. No provider signup or paid call was made for this dashboard.

The dashboard polls cached telemetry every5seconds when visible/idle, every2seconds for active investigations and every30seconds when hidden. The feed collectors keep their actual15-minute cadence while the host/service runs. Telemetry refresh time is explicitly distinct from provider retrieval time. Unknown counts stay unknown; stale/failed sources, dead workers and rejected findings remain visible. The API never starts collectors or AI, refreshes sources, or calls `LiveAgents.snapshot()`.

## Verified

Full backend suite:323testsPASS8.228s. Frontend behavioral checks:20PASS. Python/JavaScript syntax and OpenAPI drift passed. Independent review found and rechecked the fixes for misleading worker-alive/active states, numeric unknown counts and stale candidate-control eligibility;7backend tests,4existing frontend checks and8 additional independent state/control assertions passed. Direct ASGI access403; authenticated internal gateway200 without lazy agent initialization. See [review](agent-dashboard-review.md).

Actual browser checks at1440×1000 and390×844 found no document horizontal overflow. Verified populated live counts,5/5monitoring services, zero active model investigations,20candidate records, road filtering, source provenance, disabled paid action at exhausted limit, Settings open/close, failed and historical completed run stages, stable expanded evidence through refresh, advancing source countdowns and preserved five mining jobs. No new browser console errors observed. Temporary viewport overrides were reset. Screenshots and live API evidence are under `artifacts/agent-dashboard/lead/`.

At verification, model automation was paused with2attempts recorded and the restored current daily cap1. The existing two live-feed failures remain failures; no new accepted AI finding was fabricated. The later Auditor-repair still needs successful live model verification as documented in [agent integration](live-feed-agents-verification.md). Source record totals are cache snapshots and vary over time, not exhaustive global coverage. The UI does not display invented API costs/account balances. No production deployment, DNS change or remote publication occurred.
