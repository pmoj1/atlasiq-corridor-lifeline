# AI role audit — initial, baseline 284e17c

This is a read-only record/source audit, not a new model invocation or browser inspection. Evidence was captured from the running loopback API and `/Users/a111/.codex/app-data/atlasiq/mining.sqlite3` opened with SQLite `mode=ro`. No private credential file was opened. Automatic AI remained disabled, cap1/used1. Current configuration is present; `verified=false / unverified_current_process` correctly does not treat an older run as proof of the current process/key.

## What actually ran

Run `9454292ae0c869f0170013d10ac3ffda` is recorded completed from `2026-12-09T17:37:20.393949Z` to `17:37:44.158398Z` (10 December01:37AWST). It stores two role artifacts, four provider response IDs, model `gpt-6.2-sol`, token usage and actual tool events. Receipt IDs/details and original snapshot are in [the captured provenance](run-9454292ae0c869f0170013d10ac3ffda-provenance.json). Audit did not contact OpenAI to revalidate the receipts or spend additional tokens.

The historical snapshot contains192 forecast point-hours, six missing precipitation entries,186 `below threshold` labels and six `unknown` labels. Both roles explicitly decline to infer safe operation, flooding, closures or mine impact. Current weather has since changed; its freshness is separately reported. The role artifacts are not new analysis of the current forecast.

## Nine requested roles

| Role | Actual implementation / permissions | Recorded execution | Status against requested role |
|---|---|---|---|
| Atlas Prime | Generic deterministic single-worker job coordinator plus cached-feed trigger/dedupe/budget controller. `mining_jobs.py:130-227`; `mining_live_agents.py:278-339`. The name appears as an AI error-event actor at `mining_ai.py:89`, not a separate reasoning model. No external action tools. | Four stored mining jobs/76 events, all mining AI statuses `not_requested`; one live-feed analysis orchestrated. | PARTIAL. Real orchestration exists; no incident-driven multi-specialist graph/Atlas Prime reasoning execution. |
| Sentinel | Named model role at `mining_ai.py:41`; only tool `read_live_feed`, returning the actual cached weather/source snapshot and canonical source IDs (`:50-65`). Read-only, no fetch, arbitrary SQL, shell or write tool. | Two actual stored response receipts; evidence-linked weather artifact and timestamps. | PASS for bounded live-feed interpretation only; PARTIAL against broader weather hazard/spatial exposure remit. |
| Vanguard | No named runtime handler, geopolitical tools or feed integration in the live role loop. | No role artifact, receipt or event in captured main records. | MISSING. Do not display it as active. |
| Navigator | No named model role or routing/shipment tool in the live flow. Domain shipment/route records are fictional and separate. | No role artifact/receipt. | MISSING. |
| Supply | Deterministic continuity calculator exists, but there is no named Supply agent, inventory integration or replenishment tool in the live role loop. | Calculator events exist in mining jobs; no Supply model receipt. | PARTIAL domain capability; MISSING named agent role. |
| Quant | Exact deterministic financial calculator/contingency arithmetic exists in `mining.py`; model cannot override it. No named Quant agent/tool execution in live analysis. | Deterministic job events, no Quant model receipt. | PARTIAL domain capability; MISSING named agent role. |
| Oracle | Forecast interpretation is performed by Sentinel/Auditor; no separate Oracle role, calibrated operational model or uncertainty workflow. | No Oracle artifact/receipt. | MISSING. |
| Resolve | Deterministic contingency comparisons and human decision records exist. No named Resolve model/tool workflow or authorised external execution. | Main approval is QA-only; no Resolve model receipt. | PARTIAL domain capability; MISSING named agent role. |
| Auditor | Second named model role (`mining_ai.py:41`), tool `read_feed_and_analyst_findings` reads the same snapshot and prior draft; canonical citation validation (`:73-79`), human review mandatory. Same configured model, sequential bounded roles, not an independent data collector. | Two actual response receipts and a stored second-role artifact. | PASS for bounded evidence review; no comprehensive verification of supplier feasibility, source authenticity or mine impact. |

The absence of a named specialist does not require a permanently running model. Logical roles can be deterministic/tool stages, but their remit, scoped tools, actual state and evidence must exist before claiming completion.

## UI claims checked against source

`dashboard_assets/live-agents.js:8-9` explicitly advertises Sentinel/Auditor, changed real feeds, no fictional inventory and at most four requests. That matches the live implementation and historical records. `:17-19` renders returned artifacts/events/receipts and distinguishes current-process proof from recorded history. No nine-role decorative live roster was found in the inspected active source. `mining.html:6` has Agent activity and Investigations navigation; “Resolve” is a response view, not evidence that a Resolve model runs.

The generic assessment model flow (`mining_ai.py:111-173`) exposes only `get_continuity_assessment` and `get_source_evidence`. It requires both reads before accepting narrative. It does not execute a shipment lookup, document retrieval, geographic intersection, supplier verification, incident write or operational action. Main persisted mining investigations all have AI `not_requested`; tests of this path are mocked, not proof of main live execution.

## Reliability, provenance and limitations

- Real attempt count and per-UTC-day cap persist; failures/interruption count. Stale weather blocks the live model; source observation times are aged separately (`mining_live_agents.py:220-267,278-312`). Read-only GETs do not fetch providers.
- All live findings require canonical source IDs and human-review=true. A valid citation ID does not prove every natural-language claim. Two prompts using the same model are not independent factual validation of mine impact.
- External text/prior findings are treated as untrusted data; no model-controlled arbitrary URL, SQL, shell, order or dispatch tools exist (`mining_ai.py:43-51,100-108`). Single-workspace access is not enterprise tenant/role isolation.
- Actual run snapshot did not include the numerical point-heuristic threshold definition. Both roles noticed that limitation. The code uses5mm preceding-hour rain /50km/h wind (`weather.py:50-53`); these are application rules, not a calibrated disruption or official severity system. Do not invent a replacement threshold during the audit.
- Persisted run receipts have model/token/request identity, but no explicit prompt/schema/code-commit version. Add those before reproducible pilot evaluations; retain the original snapshot.
- No new model call was made to verify current credentials. Restart-disabled and cap1/used1 are safeguards, not defects to bypass for the audit.

Existing backend tests:94 passed, [log](backend-tests.log). This test result does not complete the missing six roles, spatial matching or live incident workflow.
