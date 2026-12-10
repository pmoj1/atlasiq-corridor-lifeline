# Independent backend audit — initial baseline

Baseline: `284e17c398920d30785ba555752cef8c27da5b2d`, branch `feature/master-platform-live-agents`. This report preserves findings before remediation. No product changes, paid model calls, external source requests, browser actions, or runtime database writes were performed.

## Fresh verification

- Full discovery: `.venv/bin/python artifacts/ui-audit/backend/run_audit_tests.py` — **162 tests passed**, zero failures/errors/skips; Python 3.12.16, macOS arm64; 3.585 seconds. Exact timestamps/environment: `test-results.json`; individual outcomes: `full-unittest.log`.
- OpenAI environment credentials were removed in the test subprocess and sockets restricted to loopback. Zero external connection attempts occurred. Tests exercise HTTP authentication/origin/gateway isolation, strict validation, immutable assessment/approval binding, persistence, stale-source and worker/budget failures, and deterministic engine/sensitivity behavior. Passing these tests does not establish the full requested causal workflow.
- Offline adversarial probes: `PYTHONPATH=. .venv/bin/python artifacts/ui-audit/backend/reproduce_claim_validation.py`. First invocation without PYTHONPATH failed import before execution; corrected invocation completed. Four **injected mock** provider responses; socket connection forbidden. Full output: `adversarial-results.json`.
- Existing runtime database inspected with SQLite `mode=ro`, SELECT/PRAGMA only. `quick_check=ok`; nine assessments, one approval, four investigations/four jobs, 76 job events, one live-agent run/15 events. Sanitized record metadata: `runtime-record-audit.json`. These are persisted receipts, not an independent provider-account reconciliation.

## P1 — Citation membership accepts unsupported operational assertions

`corridor_lifeline/mining_ai.py:74–84` validates strings/schema, mandatory human-review flag and membership in canonical source IDs. It does not establish that a cited record supports the claim. The offline provider returned “Verified road closure has halted the mine.” with a valid forecast-point ID to both Sentinel and Auditor. Both drafts were accepted, final status was `completed`, and the unsupported claim became the narrative. The input contained only illustrative-point weather values, no road-status or mine-operation evidence. The completion event also says findings were validated (`mining_ai.py:81`).

This is an evidence-integrity/master-compliance defect, **not evidence that the real model made this claim**. Human review and the generic interpretation notice reduce action risk; no automated dispatch occurs. Required fix: fail-closed structured evidence eligibility and explicit interpretation-only status for forecast-derived claims; operational verification must require an actual eligible operational record and supported scope. Do not represent ID/schema validation as semantic truth validation, or solve this solely with a keyword blacklist. Preserve a regression using injected valid-ID unsupported claims, including paraphrases.

## P1 — Original full causal E2E requirement is not implemented

The requested chain from real weather through geographic disruption, affected corridor/shipment, dependent mine impact and financial options is not proven by the existing demo. `corridor_lifeline/mining_domain.py:21–44` seeds fictional routes, an unconfirmed shipment, inventory assumptions, a synthetic incident and fuel dependency. `mining_domain.py:98–143` derives graph edges from stored foreign keys; this is useful traceability, not event-to-geography causal detection. `mining_jobs.py:172–188` combines scenario calculations with explicit unverified incident/source gaps; it does not create a verified incident from the real forecast. `mining_live_agents.py:217–267` supplies bounded feed interpretation, not operational matching.

Verdict for the directive's original causal E2E: **FAIL at identification of a real geographic operational disruption (step 2), with downstream automatic corridor/shipment impact matching also absent**. Bounded synthetic planning demonstrator: partial, with substantial working backend behavior. Required fix: clearly separate those acceptance scopes; an actual source event with identity, geography, time and verification status must be linked through documented matching rules before claiming the original chain complete. Do not relabel seeded associations as observed causality.

## P1 — Shared demo authentication is not enterprise tenant/RBAC isolation

`corridor_lifeline/mining_server.py:32–34,49–71` stores assessments/approvals without tenant keys and accepts a self-reported reviewer name. `mining_domain.py:1–4,61–71` explicitly uses a fictional single demonstration tenant. The gateway has tested token, Host, Origin and CSRF protections, but these do not implement authenticated user identity, organization isolation, roles or independently attributable approval authority. Required fix before multi-user pilot: authenticated identity and authorization applied to every record and transition, including tenant ownership joins and approval actor identity. Current classification: protected single-user demo, not an enterprise security boundary.

## P1 — Full agent/workflow/platform requirements remain partial

The runtime contains one completed run (`9454292ae0c869f0170013d10ac3ffda`) with four recorded Responses receipts and two actual roles, Sentinel and Auditor; model recorded as `gpt-6.2-sol`. The stored source request is Open-Meteo ECMWF AIFS at four illustrative points; model-run timestamp remains null. This supports a real bounded two-role integration with provenance, not nine independently implemented role services, a general workflow builder, verified mine telemetry, or full autonomous exposure causality. Source inspection shows browser polling and in-process workers rather than the requested distributed durable scheduler/event transport. Required fix: preserve accurate implemented/partial/planned labels and do not mark the complete master stack/workflow production-ready.

## P2 — Zero-horizon snapshot misses already-reached thresholds

With fuel=0, reserve=1, burn=1, horizon=0 and no delivery, `calculate_continuity` returns reserve/depletion threshold times null while legacy empty time is 0. `corridor_lifeline/mining.py:175–199` breaks on the only boundary before detecting initial threshold conditions. Monetary interruption/exposure of zero is correct for a zero-duration horizon. Required fix: define snapshot threshold semantics explicitly; if already empty/below reserve counts as reached at t=0, detect it after time-zero arrivals/capacity and before the final-boundary break. Add a zero-horizon regression and a time-zero confirmed-delivery counterexample.

## Acceptance limits

No new P0 exploit was established. No browser rendering, device behavior, real provider billing/account identity, commercial data licensing, cloud deployment, TLS, DNS ownership, multi-tenant security or production readiness was verified by this backend audit. Original requested causality remains FAIL despite all 162 baseline tests passing. Browser and visual scoring belong to the lead's separate evidence. No fixes are included in this initial audit.
