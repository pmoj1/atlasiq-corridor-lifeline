# Initial backend compliance audit — preserved before repairs

10 December 2026. Product baseline `f77946e`. Evidence was gathered on the preceding UI-remediation branch, then preserved on `codex/backend-audit-20261210` before backend product changes. The original UI audit remains unchanged.

**Initial verdict: LEVEL 1 — BASIC PROTOTYPE.** Actual APIs, SQLite persistence, deterministic calculations, scheduled forecasts and bounded AI helpers work in development. The complete normalized external-event → spatial exposure → shipment → mine → investigation chain is missing. Customer identity/tenant isolation and actual container/cloud acceptance are absent. No new P0 credential leak, data corruption or unauthorized operational action was established; P1 failures below are reproduced in isolated development environments.

The lead closed the actual frontend and observed a new scheduled 07:14 AWST forecast retrieval and JSON persistence with no browser polling. An independent direct USGS fetch validated 524 reports. Forecasts at illustrative coordinates and global earthquakes do not verify mine impact. The mandatory synthetic calculation returned 34.4 h reserve breach, 38.4 h physical depletion, 9.6 h interruption, AUD 240,000 exposure and AUD 205,000 potential net avoidance. Existing spherical geography helpers were also executed; no PostGIS hazard intersection is implemented.

Fresh full suite: 182/182 passed with no external socket attempts. The additional storage outage, manual receipt, schema readiness and unit metadata probes found uncovered defects; passing existing tests did not erase them. Historical model receipts were inspected read-only. No paid model call, installation, deployment, push, subscription or DNS change occurred.

## Scores

These are evidence-based composite rubric judgments, not a percentage of all specification sentences passed. The full preferred Core/Pilot inventory retains missing scope. Optional Later/Conditional technologies are listed separately. Later standalone synthetic functions do not repair the failed full workflow.

- approved technology stack percent: 21.65%.
- backend functionality percent: 40.38%.
- infrastructure readiness percent: 0.00%.
- security readiness percent: 25.00%.
- demonstration readiness percent: 56.25%.

Overall required weighted assessment: **35.91%**. First failure in the new 24-step backend chain: **step 3**, unified event normalization; PostgreSQL persistence and PostGIS exposure also fail at steps 4 and 5. This differs from the earlier 16-step UI chain.

## Findings

- **BE-01 P1: Container source context excludes a required credentials module.** Evidence: `stack-infra/docker-context-proof.json`. Required fix: Narrow exclusions/preserve required source, add context import regression. Actual Docker build still required.
- **BE-02 P1: Live-agent scheduler dies after storage outage and reports enabled without running.** Evidence: `security-ai/failure-probes.json`. Required fix: Contain persistence errors, surface worker liveness, recover without replaying indeterminate paid requests.
- **BE-03 P1: Manual AI path discards provider response IDs and token usage.** Evidence: `security-ai/failure-probes.json`. Required fix: Preserve actual bounded receipts on success and partial failure; persist through job/export paths; never invent missing usage.
- **BE-04 P1: Incompatible existing SQLite schema is reported ready despite failing writes.** Evidence: `api-db/http-verification.json`. Required fix: Read-only compatibility validation and non-ready response; preserve the existing ledger. Full versioned migrations remain open.
- **BE-05 P2: Fresh continuing forecast can be marked stale using only its first hour.** Evidence: `lead/freshness-initial.json`. Required fix: Separate retrieval age, valid coverage, failures and unknown model initialization. Preserve source timestamps.
- **BE-06 P2: Command Centre says monitoring is absent while backend monitoring is enabled.** Evidence: `lead/browser-before-background.txt`. Required fix: Update lightweight monitoring summary on every monitor status update without rebuilding hidden forecast tables.
- **BE-07 P2: Compatibility calculation silently retains conflicting unit/currency metadata.** Evidence: `api-db/http-verification.json`. Required fix: Reject unsupported metadata consistently with typed API. Existing field names specify canonical L/hour/AUD; no conversion claim.
- **BE-08 P1 release gate: Unified event persistence, spatial exposure and complete correlated workflow absent.** Evidence: `security-ai/findings.md`. Required fix: Implement normalized versioned events and geometry/time exposure linked through stored shipments/dependencies and incidents.
- **BE-09 P1 pilot gate: OIDC, authenticated roles and organization isolation absent.** Evidence: `security-ai/findings.md`. Required fix: Keep synthetic single-workspace scope until identities/memberships/tenant boundaries and real cross-tenant denials are verified.
- **BE-10 P1 release gate: PostgreSQL/PostGIS, durable independent workers and cloud/container/TLS acceptance incomplete.** Evidence: `stack-infra/architecture-findings.md`. Required fix: Prepare approved staging environment and implement justified infrastructure; do not install packages merely for a checklist.

The specialist initial findings and raw artifacts remain under api-db/, security-ai/ and stack-infra/. Their initial evidence must not be overwritten during remediation. Final reports will compare repaired checks and retain unresolved platform gates.
