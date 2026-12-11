# Independent live-agent repair review

11December2026. Scope: Sentinel-to-Auditor handoff, claim/citation limits, provider completion, cancellation, dedupe and truthful controls. No provider request, key access or runtime configuration change was performed by this reviewer.

Fresh focused command: `PYTHONPATH=tests .venv/bin/python -m unittest test_live_feed_ai test_mining_claims test_mining_live_agents test_mining_worker_recovery test_mining_ai_receipts test_live_feed_api -v`:43tests passed. Raw log `artifacts/live-agents-repair/review/focused-tests.log`.

The repaired handoff quarantines a Sentinel authority violation, passes it to Auditor as explicitly rejected/untrusted draft context, and publishes only accepted findings. Auditor still reads the same cached evidence and must pass canonical-citation validation and the same unchanged lexical authority guard. Unsupported Auditor output remains an error with empty narrative. Maximum remains4Responses requests; no model retry is introduced. This is model-assisted correction, not independent semantic fact verification.

The operating-safety guard is deliberately conservative: it detects safety/operating language, including some caveated formulations. A guard rejection does not itself prove that a source or narrative is false; passing does not establish truth or authority. The appropriate repair is evidence-only wording and Auditor correction, not weakening the rule to grant operational assurance. Exact historical failure wording was not independently inspected here; no precise root-cause claim beyond this code behavior is made.

## Initial reproducible findings

P1 provider completion: explicit provider `incomplete` with content_filter reason, `cancelled`, or `failed`, combined with syntactically valid findings, was accepted as application completed. Only incomplete/max_output_tokens was checked. Require explicit noncompleted statuses to fail closed at both model stages, preserving receipts without retry. Evidence `provider-status-probes-initial.json`.

P1 cancellation receipt retention: cancellation callback raising after first provider response was called again by terminal blocked-event emission. The second exception escaped the function, leaving the caller without returned actual receipts. Terminal notification must tolerate cancellation while preserving the error result and receipts; cancellation must still stop the next paid operation. Evidence `cancellation-probe-initial.json`.

Both findings sent to lead; no product code edited by this reviewer. Final recheck pending fixes. Existing durable attempt marker, UTC attempt count, indeterminate no-replay dedupe and60-second failure backoff remain separate safeguards; neither a cap change nor an enable action is implied by this report.

Settings source review confirms separate “save cap” and enable/pause actions. Saving a cap preserves the existing enabled flag and stored attempt history; reset timing is explicitly00:00UTC rather than local midnight. Browser interaction is not independently claimed. New frontend helper suite executed: see `frontend-tests.log` for actual assertions/count. Claim-guard source has no current diff; its known bounded lexical limitations remain.

## Completion/cancellation fix recheck

Both initial P1 reproductions are closed. Independently injected `incomplete`, `cancelled`, `failed`, `queued` and `in_progress` provider states at each of the two response boundaries:10probes all returned application error with empty narrative, retained actual receipt and no additional provider callback. Independent cancellation after the first returned response now returns an error result with1actual receipt and exactly1request; terminal notification failure no longer discards receipts.

Evidence `fixed-independent-probes.json`. Fresh affected backend suite:45tests passed, log `fixed-focused-tests.log`. No claim guard weakening or retry introduced. Absent status remains compatible with older injected test fixtures; explicit noncompleted provider state is rejected. Attempt-limit persistence remediation is separately pending and is not covered by this narrow closure.

## Durable limit settings recheck

Reviewed shared SQLite transaction for settings and configuration-event persistence, previous in-memory limit rollback, disable/cancel behavior and explicit persistence-error gate in both manual entry and worker check. Fresh limit/live-worker/API focused suite:27tests passed, log `limit-focused-tests.log`.

Additional independent real SQLite trigger probe aborted the event INSERT after the settings write. Both memory and stored limit remained2, stored enabled remainedfalse, manual request returned storage_error, and direct worker check made0injected model calls. After removing the injected failure, successful explicit save to4 cleared the gate. Evidence `atomic-limit-independent-probe.json`. This independently verifies transaction rollback, rather than merely mocking the save helper. No real configuration or provider call was changed. No unresolved blocker found in this bounded repair; lead’s real execution verification remains separate.

## Evidence-only prompt recovery

Independent negative-disclaimer probe established a possible lexical failure mode: “This notice does not establish a verified closure or mine impact.” rejects both categories, while “Human assessment remains required.” passes. This does not establish the actual wording of earlier rejected live drafts, which was not retained.

Reviewed subsequent prompt-only repair: both roles are instructed to report supplied facts, measurements/units, source timestamps and named missing fields; platform authority disclaimers stay outside model prose; rejected drafts are rewritten rather than repeated. Canonical citation validation, four-request bound and unchanged authority guard remain. New mocked provider-format regression and existing adversarial guard suite:19tests passed, log `prompt-recovery-tests.log`. No live provider request by this reviewer. Prompt adherence remains model behavior checked by existing output/citation/authority validation, not a new deterministic semantic guarantee. No blocker found in this bounded prompt change.

## Derived-health dedupe repair — 12 December 2026

Independent replay of `verified-automatic-run.json` and `verified-automatic-run-2.json` recorded snapshots confirms identical v2 factual fingerprints. Differences are8aircraft record statuses,1source receipt status and2derived clock fields. Changing an original observation timestamp changes the fingerprint. Evidence `dedupe-recorded-snapshot-probe.json`.

Source review confirms provider action/status, original observation/event/ingestion dates, geometry and forecast values remain factual inputs; recursive derived health/retrieval ages and source-health receipts do not create new paid-analysis content. Stale evidence gating remains separate. Exact current-hash lookup includes completed/indeterminate records; compatibility fallback recalculates only24recent stored completed/indeterminate snapshots without modifying history. This is a bounded legacy compatibility window, not a guarantee for all older v1 history.

Fresh `test_live_agent_limits test_mining_live_agents test_mining_worker_recovery` suite:28tests passed, log `dedupe-focused-tests.log`, including old-hash completed/indeterminate preservation, stale selected-record blocking, and eight-aircraft age-only change with no extra attempt. No blocker found for the reproduced duplicate-run defect; no model request or live cap/configuration change performed by this reviewer.
