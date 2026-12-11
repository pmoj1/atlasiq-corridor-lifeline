# Independent agent dashboard review

11December2026. Review scope: truthful worker/execution states, cached status reads, authorization, explicit controls, null/unknown counts and safe source rendering. Product files are read-only for this reviewer.

## Established backend contract

`mining_live_agents.status(include_snapshots=False)` reports enabled, scheduler liveness, execution state, pending manual request/persistence, used attempts (null on storage failure), daily attempt limit, cached coverage and recorded run/event history. A live scheduler does not establish an active paid model request. Paused automatic monitoring can coexist with explicit manual investigation. Attempts are not a dollar spending limit.

`connection_status()` checks process-local recorded proof for the exact configured credential/model without requesting the provider. Configuration does not establish verified access. Historical receipts/tokens do not establish current account balance, total account spend or remaining provider credits. No billing/organization usage connection has been independently established.

The new projection/UI are under implementation. No final feature or rendering verdict is recorded at this checkpoint. Source review and focused test evidence will be appended once stable implementation lands. Existing earlier AI/feed tests are not counted as new dashboard verification.

## Independent checks on landed implementation

Fresh `PYTHONPATH=tests .venv/bin/python -m unittest test_agent_dashboard -v`:7tests passed. Bundled Node `--test tests/frontend-live-agents.test.cjs`:4tests passed. Logs preserved under `artifacts/agent-dashboard/review/`. These verify cached projection, unknown totals, paused/budget state separation, bounded balanced actual-record queue, canonical identity, public VIC exclusion, metadata-only history, sanitized exceptions and heartbeat age. Heartbeats are explicitly self-reported, not independent process-liveness proof.

Additional isolated offline API probe: unauthenticated direct ASGI GET `/api/v1/agents/dashboard` returned403; authorized in-process gateway returned200. Existing `_live_agents` remained null after GET; no paid provider or source refresh was invoked. All5uninitialized collectors remained unknown. Evidence `api-probe.json`.

Initial frontend finding P1: role helper ignored worker_error/storage_error and dead worker, showing enabled model roles as “Watching for change”; top status could likewise advertise green enabled automation. Explicit checking/preflight also initially counted as model execution. Lead notified for correction; initial role projections preserved in `state-probes-initial.json`. P2: unknown_collectors integer was checked via `.length`, hiding the unknown-total explanation. Await final recheck before closing these source findings.

Untrusted source/model text is rendered with textContent; source hyperlinks permit web schemes without credentials. Current new CSS is allowlisted and linked in HTML. Metadata-only recent runs intentionally obtain full findings/provenance through the selected-run provenance endpoint. Browser/responsive rendering is owned by lead and not independently claimed here.

## Final source recheck

The recorded truthfulness findings are closed for the tested states. Actual activity now requires running service state plus an actual running run. Dead/error workers show Blocked, unknown attempts show Unconfirmed, collector unknown-count explanation uses the integer count, and selected-candidate buttons are recalculated each poll. An open collector disclosure remains open across refreshed metadata.

Fresh independent extracted-helper checks:8assertions passed for worker/storage failure, checking without a real running run, unknown counts, exhausted budget, running execution and valid paused manual invocation. Existing4frontend tests passed again. Evidence `state-probes-fixed.json`, `final-frontend-probes.cjs` and `.log`. No unresolved P1 found in reviewed dashboard source/API behavior. This is not browser, responsive-layout, paid-execution or account-billing verification. Lead owns separate visual/end-to-end verification.
