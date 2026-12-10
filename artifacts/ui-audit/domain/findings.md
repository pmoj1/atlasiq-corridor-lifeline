# Domain, source and E2E findings — initial audit

Baseline: `284e17c398920d30785ba555752cef8c27da5b2d`. Initial findings are preserved before remediation. Product/test source was read-only; artifacts only were written. See [context/hash record](audit-context.json), [HTTP capture](http-initial.json), [read-only database capture](database-initial.json), [16-step result](e2e-initial.json), and [AI role audit](ai-role-audit.md).

## Verdict and exact failure

**EARLY PROTOTYPE for the specified complete disruption-to-decision workflow.** The first break is **step2**, geographic disruption identification. Real model point forecasts have been received, but no provenance-linked geographic hazard/disruption is created or supplied as a complete, spatially intersecting synthetic fixture. **Step3** also fails: no spatiotemporal event-to-route exposure is computed. A stored synthetic incident's `route_id` and a schematic polyline do not establish current weather impact.

This is not evidence that the current benign forecast should generate an incident. The correct current outcome can be “no disruption established.” To demonstrate a positive event chain, use an explicitly labelled, reproducible synthetic geographic disruption fixture or verified incident feed. Never manufacture a road closure or promote a rain rule into a verified operational event.

## D01 — P1: weather-to-route impact chain absent

Evidence: `mining_monitor.py:27-56` retrieves forecasts at four illustrative points; `weather.py:50-53` adds simple point labels. `mining_domain.py:30-44` creates the route/incident as fictional seed records. `:98-143` builds FK/dependency edges, not geographic exposure. The captured live API has no hazard polygon, disruption ID, affected-route evidence, temporal overlap or verified closure; USGS is `not_fetched`.

Corrective action: implement a provenance-bearing event/exposure contract with geometry, source/observation/forecast-valid times, uncertainty and verification. Demonstrate an appropriate spatial+temporal route match using real route data or a plainly synthetic fixture. A match means potential exposure, not closure. Include negative/stale/missing/false-spatial-match tests. Do not invent severity thresholds or pretend benign current weather is disruptive.

Acceptance: one source/fixture event ID is traceable through an exposure record to an existing route, with reproducible geometry/time evidence and visible unknowns. A remote/non-overlapping event produces no affected route.

## D02 — P1: the operational graph is stored and functional, but not causal intelligence

Evidence: live network has11nodes/8edges/0missing-FK gaps. Shipment `3f6d831f-86d6-566a-8daf-f50ce008b19c` stores real application UUID links to supplier, route and resource, but `simulated=true`, `confirmed=false`, ETA48h. Graph construction (`mining_domain.py:98-143`) explicitly uses persisted FKs and excludes `site_id` ownership from causal edges. This is a valid fictional dependency graph; calling it merely decorative would be inaccurate. It is not evidence of live supply-chain impact.

The calculator reads `scenario.inputs` (`mining.py:310-355`; `mining_server.py:40-46`), not inventory observations or disruption-updated shipment ETAs. The default scenario (`mining.py:358-376`) independently assigns inventory, delivery delay and hourly loss. Matching names/numbers do not create an evidential join to the domain UUIDs.

Corrective action: persist assessment site/resource/shipment/exposure IDs and input provenance, then derive read-only scenario context from those stored records. Keep fictional assumptions explicit. Link changed source exposure to an explicit delay scenario/human hypothesis rather than silently changing operational facts.

Acceptance: selecting a traced shipment identifies its resource/site, saved scenario and causal evidence; changing its permitted scenario does not mutate verified operational observations.

## D03 — P1: incident creation/impact lifecycle is incomplete

Evidence: main DB has one seeded synthetic incident (`open`, version1) and **zero** domain audit rows. API exposes detail/audit/transition (`api_v1.py:253-279`); `Domain.transition` (`mining_domain.py:73-95`) correctly checks versions and writes a transactional audit. No source-triggered incident creation/deduplication or ownership/assignment workflow is present. Existing tests demonstrate manual transitions in temporary DBs, not an actual weather-created main incident.

Corrective action: add explicit manual/fixture incident creation with stable source/exposure references and idempotent dedupe; connect immutable audit events to investigation and decision records. Add a separate controlled demo record for browser tests, leaving main records untouched.

Acceptance: event/exposure→incident→investigation→review state transition is reproducible, version-conflicts are rejected, and the stored audit identifies the triggering evidence and actor.

## D04 — P1: nine-role AI specification only partly implemented

Evidence: one main live run has two role artifacts and four actual provider receipts. Role loop contains Sentinel/Auditor only (`mining_ai.py:41`). Atlas Prime is generic deterministic coordination; Vanguard, Navigator, Supply, Quant, Oracle and Resolve have no named model/tool execution. Calculators/comparison exist independently, so do not misreport those domain functions as absent. See [role-by-role permissions and receipts](ai-role-audit.md).

Corrective action: expose the nine logical roles honestly as implemented/partial/unavailable with actual capabilities. Implement only needed bounded specialist stages over authorised records; no requirement for nine continuously consuming models. Keep any deferred roles visibly unavailable. Do not fabricate executions to satisfy the roster.

Acceptance: every active role resolves to a persisted run/stage/tool/result; absent roles make no claims. A complete demo investigation consumes the selected incident/exposure and authoritative calculations, rather than an unrelated weather-only snapshot.

## D05 — P2: historical AI findings are authentic recorded evidence, not current operational proof

Evidence: run `9454292ae0c869f0170013d10ac3ffda` completed at17:37:44UTC with a partial192-hour-record snapshot and six missing precipitation values. Current capture at22:08UTC has a newer weather snapshot (`ok`, model-run unknown). `mining_intelligence.py:24-92` correctly separates immutable recorded snapshot and current freshness. Current-process connection is unverified after restart; configured=true is not historical/current access proof.

Corrective action: retain this distinction in every rendered summary/export, and show recorded analysis age plus current freshness separately. A new paid call requires explicit user controls/budget; do not bypass cap1/used1 to “fix” the historical result.

Acceptance: the old artifact remains byte-equivalent when current weather changes, current status is separate, and replacement credentials/restart do not inherit proof.

## D06 — P2: point heuristic and run reproducibility metadata are incomplete

Evidence: `weather.py:50-53` uses5mm rain /50km/h wind to label point exposure; the historical snapshot/model artifacts explicitly say the threshold was not defined in tool data. The rule is not an official hazard/closure classifier. Actual receipts record model/token identity, but not prompt/schema/code version.

Corrective action: expose existing rule definition/version/units and its uncalibrated scope, without inventing new thresholds. Record prompt, schema and application commit/version for future model runs. Do not relabel old snapshots or refresh their timestamps.

Acceptance: an analyst can reproduce a label and identify the exact interpretation code/prompt used, while missing measurements remain unknown.

## Verified working subflows and guardrails

- Actual current cached AIFS/Open-Meteo forecasts:4sites×48hours, source URL/request URL, validity times, separate fetch time; `model_run_at=null` remains visible. API evaluation licence status says commercial API licence is not configured; no commercial entitlement was independently verified here.
- Saved assessment replay:38.4h depletion,9.6h engineering interruption,240000AUD hypothetical exposure. Financial outputs use exact accounting/half-up cents; no binary monetary tail. Alternative205000AUD headline is complete only within the stated model. Reduced-burn225000AUD is partial with production impacts excluded.
- Existing assessment-bound QA approval is persisted with reviewer/reason/time and `execution_status=not_executed`; it proves storage, not a real manager's identity or operational authorisation (`mining_server.py:56-70`).
- Main live agents are disabled, daily cap1 and used1. No attempt, cap, incident or decision was changed by this audit. Read-only requests did not invoke provider refresh/model endpoints.
- **94 existing mining/backend tests passed** in3.021s; [actual log](backend-tests.log). They include mocked provider/model and temporary-database tests. They do not prove a complete source→geography→shipment workflow or browser interactions.

## Audit boundary

No product remediation was performed before this initial audit was sealed. No browser control, new external data collection, private key access, paid model request, agent enable, cap change, external message, purchase, DNS change or deployment occurred. UI interaction/screenshots and weighted scoring belong to the separate lead/UI audit; this sub-audit does not claim those checks passed.
