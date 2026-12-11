# Live investigation repair — 12 December 2026 (AWST)

## Verified outcome

Four new real live-feed investigations completed and passed the existing citation/authority validation. Each has four provider-returned OpenAI response receipts, an immutable source snapshot, the exact bounded model-tool projection, actual actor/tool events and mandatory human review. The failed attempts remain failed in history.

| Run | UTC start | Result |
|---|---|---|
| `0663a84c70c6b8e5f83033b3bafbfe42` | 11December15:17:53 | Both roles executed; final authority validation rejected the draft. Four receipts retained. |
| `b96b919937868543fa5bc946b16ad449` | 11December15:22:21 | Selected WA water-over-road report completed with Sentinel and Auditor. Four receipts. |
| `ce87afce83513970029a2eb00aa37294` | 11December20:27:53 | Automatic current-feed investigation completed. Four receipts. |
| `bbe942ee40d490b652fbfca0a5436672` | 11December20:29:14 | Automatic investigation completed; later diagnosed as an unnecessary age-only repeat. Four receipts; attempt remains counted. |
| `deeb02fd7f6ce74297232bc0f70ddc1f` | 11December20:34:52 | Automatic investigation after the deduplication repair completed on refreshed source facts. Four receipts. |

Findings included provider-attributed Marble Bar Road notices, forecast values at explicitly illustrative points, and mismatched date/timestamp fields in GDELT/GDACS records. Original links and dates are inspectable. Example spot checks matched the road notice's “Road open with caution” label and the GDELT event date2016-12-13/batch20:30UTC/retrieval20:26:50UTC in the recorded snapshot. These are AI interpretations of source context, not established mine impacts or operational authority.

## Repairs

1. Both roles now produce concise source facts, units, timestamps and missing fields; the platform supplies authority limitations separately. This avoids repeating disclaimer constructions that the conservative lexical guard can reject. A negative-disclaimer false positive was reproduced offline, but earlier rejected wording was not retained, so its exact historical cause is unknown. The guard itself was not weakened.
2. Explicit noncompleted provider statuses are rejected at tool-decision and answer boundaries after retaining the actual receipt. Failed/cancelled/incomplete/queued/in-progress responses cannot become completed findings. Cancellation of a later operation cannot discard an already received response receipt.
3. Settings and their configuration event save in one SQLite transaction. A failure restores the previous cap, disables/cancels queued work and blocks further analysis until settings save successfully. Attempt counts and prior runs are not reset or deleted.
4. Saving a daily cap is separate from Enable/Pause automation. It preserves automation state and history. The next00:00UTC reset is shown explicitly. “Follow latest execution” tracks new automatic runs; choosing history disables following until rechecked. Normal budget exhaustion is amber, distinct from service failure.
5. Facts-only fingerprinting excludes derived freshness/health, errors, transport dates and source-health receipts. Current stale-data gating and UI ageing remain intact. Actual observation dates, geometry, provider status/actions, news dates, selected record and forecast values still change the fingerprint. An exact lookup plus a read-only24-recent-run compatibility check prevents replay of recently completed/indeterminate old-format snapshots without modifying history.

Actual comparison of `ce87…` and `bbe9…` found only eight aircraft current→stale labels and one source ok→stale label, aside from transport/as-of metadata. Their repaired factual fingerprints match. This fixed the cause of the unnecessary repeat rather than increasing the limit to mask it. In the subsequent real ageing check, aircraft health became stale while the worker remained waiting_for_change and the attempt count stayed7; before/after API proofs are saved in the lead artifacts.

## Current operating policy

Founder explicitly requested that failed investigations and the daily limit be repaired and agents enabled. The final cap is8live-feed attempts per UTC day, including failures;7were recorded at final verification. No counter was reset. Automatic analysis is enabled, bounded to four model requests per attempt and changed usable cached evidence. The remaining slot is for genuinely changed source facts. The next reset is12December2026at08:00AWST (00:00UTC). This is an attempt cap, not an account-wide monetary budget; legacy manual scenario jobs have separate existing controls.

Feed collection remains on its actual15-minute schedule. The agent worker polls every30seconds and waits between changes; it is not a continuously reasoning persona. The dashboard follows actual persisted events and never fabricates working activity. Main8780 and the separate local workflow worker were restarted; the host must remain awake/running. Restart intentionally pauses model automation until explicitly re-enabled. This repair is not a cloud or production deployment.

## Verification

Final full backend suite:336testsPASS. Frontend behavioral suite:26PASS. Python/JavaScript syntax, OpenAPI drift and diff checks passed. Independent review covers noncompleted provider states, cancellation receipts, real SQLite rollback injection and the actual age-only snapshot comparison; see [independent review](live-agents-repair-review.md).

Real browser checks confirmed separate cap-save/enable controls, history counts preserved, current run following, real Sentinel/Auditor handoffs and completed findings, and actual response receipts. New limit/follow controls were checked at1440px and390px with no document horizontal overflow; temporary viewport overrides were reset. Live evidence is under `artifacts/live-agents-repair/lead/`. The server stopped between sessions; the completed selected-road result was verified from the durable ledger before restart. A temporary disk-write failure was resolved by clearing only the rebuildable npm download cache, then verifying a file write and a rolled-back SQLite write transaction before further model calls. Repository files, credentials and investigation history were preserved.

Model/schema/authority validation is not a complete semantic fact checker. Commercial source rights, complete geospatial exposure, enterprise identity/PostGIS and hosted deployment remain separate outstanding work. No provider account, DNS change, cloud purchase, external dispatch or remote push occurred.
