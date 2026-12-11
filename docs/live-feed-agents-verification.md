# Live-feed agent integration — 11 December 2026

## Implemented

The existing Sentinel/Auditor pipeline now reads bounded cached GDACS/NASA hazards, Main Roads WA notices, ADSB.lol Perth samples, GDELT Events metadata, USGS events and Australian/legacy point forecasts. These feeds require no new provider account. Model analysis uses the founder's existing OpenAI connection; it is not free model inference.

Canonical source IDs, dates, original links, geometry roles, provider health and limitations are preserved. Synthetic operations and public-origin Victoria records are excluded. Full polygon vertices are omitted from model context. The candidate snapshot is bounded to100records/160KB with balanced layer sampling; the model tool receives at most32records. The exact model tool projection and citation IDs are retained for new results. Forecast nested lists are explicitly limited to24entries. This does not prove spatial intersection or a mine impact.

`POST /api/v1/live-agents/investigate` accepts an optional canonical `record_id`, validates it against permitted cache records and queues one run without enabling automatic analysis. It preserves daily attempt limits, single-flight execution, durable attempted markers, deduplication, backoff and disable-after-restart behavior. Snapshot/status reads never fetch providers or call the model. Manual requests and automatic analysis share the same attempt budget. A queued request is process-local until its run is persisted; restart does not silently replay it.

Agent activity adds explicit investigation, complete backend-returned run selection, actual persisted actor/tool events, citation-linked source cards, real response IDs/usage and error/rejection reasons. Selected supported real map records expose “Investigate this live record”; fictional assets/routes do not. Original source data is rendered as text. Source links permit only HTTP(S) without embedded credentials. Backend auth, Host/Origin/CSRF and rate limits are preserved.

The bounded two-role pipeline makes at most four model requests. A rejected Sentinel draft now goes to the Auditor for an independent correction within that limit. Unsupported draft text remains private to that in-memory review and is never published as accepted findings or persisted in the returned rejection receipt. Rejected claim categories are retained. The final Auditor output must pass the unchanged authority guard and cite supplied IDs; no external operational action is available. This lexical guard remains incomplete semantic verification, and all output requires human review.

## Actual live execution and blockers

Two genuine, founder-authorized attempts ran against public cached feeds:

1. `375e2ee65629a9fabde081dd9152e9a4`, started2026-12-11T14:48:00UTC: Sentinel requested the actual evidence tool and received100candidate records/11source receipts. Two real OpenAI responses were returned. The structured answer failed parsing/validation after using the1000-output-token allowance. The older code did not preserve the provider incomplete-status field, so the exact cause is not established. No successful finding was stored.
2. `ae5db6f2b5d71aa4ccbf57408bc8d7d5`, started2026-12-11T14:51:41UTC: the founder explicitly approved one extra attempt. The smaller32-record/11-receipt tool context was returned, and two real OpenAI responses were received. The analyst answer was rejected under `operating_safety`. No successful finding was stored, and the Auditor did not run in that version.

The daily limit was temporarily2 for the approved extra attempt, then restored to1 with automatic analysis disabled. Both attempts remain counted; the selected-record browser action subsequently returned “Daily model attempt cap reached” without another provider request. Do not reset the counter, relabel these attempts successful, or infer that historical receipt IDs verify a restarted process.

The subsequent Auditor-correction handoff and improved output-limit handling passed offline tests but **have not had a successful live end-to-end model run**. No third paid attempt was made. Automatic analysis remains paused. Live completion verification requires another authorized attempt or a later allowed day; it must not be advertised as complete yet. Free feeds do not include live vessels, customer fleet or rail operating status. Original article text is not fetched, and no general web research tool is exposed.

## Verification

Final full backend suite:316testsPASS. Frontend behavioral checks:17PASS. Python/JS syntax, OpenAPI drift and diff whitespace checks passed. New tests cover canonical selection, balanced feed/byte bounds, restricted/synthetic exclusion, deduplication, one-shot budget/single-flight/immutable snapshots, API auth/strict bodies, historical provenance, source-link safety, incomplete responses and Auditor correction/rejection. The existing authority-adversary suite still rejects unsupported claims; its expected request count changed from2to4 to include the bounded reviewer handoff.

Real browser checks: initial-load race identified and fixed; current cap/history loaded; both actual attempts showed persisted tool execution; selected news record reached the budget guard; no new console errors observed; screenshots and provider-returned receipts saved under `artifacts/live-feed-agents/lead/`. These are actual failed-run evidence, not a simulated successful demonstration.

Specialists contributed the initial AI/UI/evidence work. Their sessions ended at the assistant account usage limit; the lead completed integration and testing. Independent final review of the integrated increment remains pending. This is a locally tested implementation with known live-validation and enterprise/cloud gaps, not a production signoff. No publication, hosting purchase, DNS change, provider signup or operational dispatch occurred.
