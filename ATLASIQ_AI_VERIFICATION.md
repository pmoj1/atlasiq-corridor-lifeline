# AtlasIQ AI verification — 10 December 2026

**Status: partially implemented, bounded read-only AI integration.** This is not a verified nine-agent autonomous platform or a general semantic truth validator. Product baseline: `f77946e`; initial audit preserved at `fd20f59`; repairs reviewed on `codex/backend-remediation-20261210`. No fresh paid model request, account verification or attempt-cap change was performed during this audit/remediation.

## Actual integration and evidence

AtlasIQ calls OpenAI Responses using a small urllib REST adapter, not an installed OpenAI SDK or LangGraph graph. The model is configurable; there is no hardcoded model entitlement. Tools return bounded platform snapshots, not arbitrary SQL, shell, external URLs or operational dispatch. The automatic analysis inspects cached real feed context, separately from synthetic mining inputs. Manual investigations read a saved assessment and source evidence, with deterministic calculations retained when AI fails.

The read-only runtime inspection found one historical completed run, `9454292ae0c869f0170013d10ac3ffda`, with four recorded Responses IDs/token receipts, two roles and model recorded as `gpt-6.2-sol`. Its recorded finish was 10 December 2026 01:37:44 AWST; forecast source was Open-Meteo at four illustrative points, and model initialization time remained unknown. The stored execution status was `not_executed`. These records establish historical evidence only; they do not verify the current key, provider account, billing amount or operational mine impact. The founder's existing used-one attempt state/cap was not changed. See [sanitized historical records](artifacts/backend-audit/security-ai/historical-ai-records.json).

Current-process connection proof uses an exact credential/model identity, is reset on restart/key replacement, and depends on actual returned receipts. Historic records do not grant a new key verification. No real credential file was read during this work.

## Nine logical roles

| Role | Actual implementation | Status |
|---|---|---|
| Atlas Prime | Deterministic JobManager coordinates stored assessment, source checks, calculations and briefing; not a full stateful agent graph | Partial |
| Sentinel | First bounded model role reads live feed snapshot | Implemented within two-role workflow; historical receipt evidence |
| Auditor | Second bounded model role rereads snapshot and first draft | Implemented within two-role workflow; semantic validation remains limited |
| Vanguard | No dedicated geopolitical agent/tools/workflow | Missing |
| Navigator | No dedicated logistics agent/tools/workflow | Missing |
| Supply | Inventory/continuity deterministic functions exist; no dedicated named model agent | Partial domain capability; AI agent missing |
| Quant | Deterministic financial calculations exist; no dedicated named model agent | Partial domain capability; AI agent missing |
| Oracle | No dedicated predictive agent or calibrated model | Missing |
| Resolve | Deterministic contingency comparison exists; no independent named model agent | Partial domain capability; AI agent missing |

A calculator or a role label is not proof that a named AI agent executed. Authorized tenant-scoped document retrieval, embeddings/vector search, general graph orchestration and cross-agent permissioned operational retrieval remain missing.

## Receipt repair: SEC-AI-02

The initial audit reproduced manual investigations discarding response IDs/token usage despite receiving them. The repaired manual path now returns `model_calls` with only provider-returned response ID/model and whitelisted nonnegative integer usage fields. Unavailable ID/model remain null and usage remains empty; counts are never invented. Unknown/private usage fields, strings, booleans and negative values are omitted. Receipts received before timeout, tool validation failure or claim rejection remain available.

New tests exercise actual isolated JobManager execution, persistent investigation/job records, manager restart and JSON serialization of the returned job, for both completed and partial-failure model interpretation. This verifies backend record/export preservation, not a new browser download acceptance claim. Historical records lacking receipts are not backfilled or reinterpreted. See [affected tests](artifacts/backend-audit/remediation/security-ai/affected-test-results.json) and [initial reproduction after repair](artifacts/backend-audit/remediation/security-ai/initial-repro-after-repair.json).

## Worker recovery repair: SEC-AI-01

The initial audit reproduced a temporary run-write outage killing the scheduler while status falsely returned enabled/waiting. The repair contains SQLite failures, exposes `worker_alive` and `persistence_pending`, returns an unknown attempt count rather than zero during unavailable storage, and preserves unsaved run state in memory for persistence recovery. No provider operation begins while pending state cannot be saved. An explicitly enabled dead scheduler can be replaced; stop still disables/terminates scheduling during storage outage.

A durable `provider_attempted` marker is written before crossing the model callback boundary. A service restart after that marker but before a completed result conservatively marks the run **indeterminate** and blocks automatic replay of identical content. The marker cannot prove that billing occurred: a crash can occur before the actual request. This conservative uncertainty is intentional. A completed result whose final save failed is retried as a persistence write, not as a new model call. Pre-provider write failures are conservatively accounted and respect existing backoff/budget behavior. Legacy unmarked interrupted records retain their previous interruption/backoff contract.

This remains an in-process daemon, not an independent durable queue system. Pending memory can be lost on process death; durable running markers then protect known attempted content. Different changed content can still create a new capped attempt. Failed provider analysis retains existing bounded retry behavior; this repair does not guarantee exactly-once provider billing, a distributed transaction or automatic recovery from every host failure. Browser-independent monitoring requires the backend process/Mac to remain active. Restart disables automatic analysis. An in-flight request may finish after pause/stop.

## Limits, permissions and cost controls

Automatic analysis defaults to four attempts per UTC day, configurable1–24; failures/interrupted attempts count. Each attempt has at most four Responses requests, output limits300/1000 for each role phase, a25-second socket timeout and1MB response bound. Manual analysis uses at most three request rounds,1800 output tokens/request, a separate request rate limit and the same fixed provider transport; it does not consume the automatic cap. Read-only tool selection and empty arguments are checked. No orders, supplier messages, route commands or production changes can be executed.

These are attempt/request/output bounds, not a monetary budget. There is no complete input-token budget, price registry, USD/AUD spend ledger or guaranteed total-task deadline. Receipt metadata enables future accounting but is not a verified cost estimate. No fresh pricing/account/billing query was performed.

Lexical claim screening rejects tested unsupported operational assertions, with mandatory human review and operational-authority flags always `not_established`. Canonical source-ID membership and the screen do not establish factual grounding, source authenticity, semantic entailment, real closures, operating safety or numeric consistency of all model prose. Broader semantic grounding remains **PARTIAL**.

## Executed checks and remaining gates

Fresh initial baseline:182/182 unittest cases, credential-free with external sockets blocked. Remediation affected suite:51/51 cases, including six new worker-recovery and six new manual-receipt tests, plus live agents, claims, jobs, service and typed API. Simulated model/source data are explicitly injected; worker threads, temporary SQLite persistence and loopback HTTP are real. Full integrated results belong to the lead's [final test evidence](artifacts/backend-audit/remediation/tests/test-results.json); no additional full-suite count is claimed here.

Remaining pilot gates include authenticated users/roles/tenants, source-to-exposure causal matching, permissioned retrieval, durable independently monitored workers, broader provider/claim evaluation, complete audit/cost records and deployment/recovery verification. A successful bounded model demonstration does not satisfy these gates.

## Integrated lead verification and runtime handover

The final integrated backend suite passed **215/215**, with zero failures/errors/skips; all **11 Node behavior checks** also passed. Syntax, actual generated OpenAPI drift and offline corridor examples passed. These counts are separate from specialist focused probes. [Exact final results/source hashes](artifacts/backend-audit/remediation/tests/test-results.json).

The lead replayed an actual isolated API/job/incident/planning-decision/export subset and checked all eight current views at 1440×900, including reload and downloaded briefing. This does not complete the missing source-event/spatial chain. After a private local backup, main port 8780 was restarted with the existing data and explicit weather monitoring; readiness/core compatibility and database integrity are OK. Automatic AI remains disabled with cap 1 / used 1 and the historical run preserved. The app normally loads its configured key; auditors did not read or display secret values. QA services were stopped. [Runtime evidence](artifacts/backend-audit/remediation/main-runtime-final.json). Full classification remains **LEVEL 1 — BASIC PROTOTYPE**, as defined in [the compliance report](ATLASIQ_BACKEND_COMPLIANCE_REPORT.md). No paid call, remote push or cloud deployment occurred.
