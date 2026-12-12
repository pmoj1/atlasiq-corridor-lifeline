# Chief of Staff implementation and acceptance status

Checkpoint: 12 December 2026, Australia/Perth. This report describes the current local implementation. Current screenshots and code publication are verified in the release record; the preceding Office checkpoint remains historical.

## Implemented organisation

AtlasIQ now has a durable Chief of Staff investigation loop, an Atlas Prime scheduler and eight specialist executors. The case supervisor and scheduler are deterministic Python services. Specialists call bounded evidence or calculation tools; optional paid reasoning uses the existing shared model service. Role names and animated characters do not imply ten independent model processes.

| Role | Current executor responsibility | Execution boundary |
| --- | --- | --- |
| Chief of Staff | Check acceptance coverage, reject gaps/unsupported IDs, assign targeted revisions and assemble the briefing | Deterministic supervision; optional semantic Chief model review is a separately budgeted path |
| Atlas Prime | Claim durable tasks, enforce dependencies, ownership, leases, limits and cancellation | Deterministic scheduler |
| Sentinel | Inspect cached environmental evidence; optionally request the correlated Chief/Auditor model review | Source tool or explicitly selected bounded model path |
| Vanguard | Inspect relevant cached news/geopolitical metadata | Source tool; no invented article text or unrestricted news research |
| Navigator | Inspect available transport/route records | Source tool; map geography does not establish operating status |
| Supply | Recalculate fuel/resource continuity from a selected saved assessment | Deterministic calculation; supplied operating data is synthetic |
| Quant | Reproduce downtime exposure and stated financial basis | Deterministic calculation in AUD; no invented realised loss |
| Oracle | Inspect forecasts or calculate nine arrival/consumption sensitivity scenarios | Forecast tool or deterministic scenarios; no calibrated predictive-accuracy claim |
| Resolve | Compare saved contingencies and their assumptions | Deterministic comparison; no external dispatch/order/payment |
| Auditor | Check captured evidence IDs and available authoritative calculations | Deterministic audit; a model Auditor also independently reviews optional semantic Chief output |

Global cases select relevant source roles using scope and brief keywords; mining cases can include saved synthetic calculation roles. Explicit custom acceptance questions remain visible. A generic successful role check cannot establish an answer to an unrelated question.

## Durable review loop

`ChiefOfStaff` persists cases, tasks, attempts, dependencies, requirements, review decisions and ordered events in the existing SQLite ledger. The worker claims a task before executing it and records its output before presenting completion. Lease expiry, cancelled work and uncertain external outcomes remain explicit; paid attempts are not silently replayed after a crash.

The loop assigns specialist work, collects outputs, checks acceptance and audit issues, and schedules a targeted revision only when the remaining defect is meaningfully correctable. Each revision names the affected role, defect, expected output and parent review. Repeated identical defects, missing evidence, unavailable inputs or reached limits stop further automatic work.

Default case limits are three review cycles, 32 tasks, two attempts per task, two repeated identical failures, 300 seconds execution time and 180 seconds of pending external wait. The default paid-case ceiling is four model requests and a 32,000-token accounting allowance. Limits are validated by the backend; the UI does not reset counters to make work look active.

Case outcomes include completed, completed with limitations, waiting for evidence, needs human input, budget blocked, paused, failed and cancelled. A completed briefing answers the listed acceptance questions and preserves limitations. Unrestricted research coverage of the entire free-text brief is not established by a generic case completion.

## Optional semantic Chief and independent Auditor

When paid mode is explicitly selected, the Sentinel task hands a correlated request to the existing `service.live_agents` singleton. A dedicated Chief model review receives the exact original question and a bounded captured evidence/calculation tool. It produces a structured overall answer, relevant specialist subquestions, evidence IDs and corrective issues. An independent model Auditor reads that same recorded context and the proposed answer, then returns its own checked result.

The provider path makes at most four Responses requests in total: a read-only tool request and structured answer for each of the two model reviewers. Context is bounded to an 8 KB projection with omission counts. Available scenario calculations remain labelled synthetic and are supplied by deterministic tools. The model cannot fetch arbitrary webpages, issue shell commands, alter the database or perform an operational action.

Chief requests share the saved live-agent daily attempt allowance, observed as eight attempts/day and eight used at this checkpoint. Failures count. This is not a fresh allowance per agent, revision or case. The allowance resets at UTC midnight, which is 08:00 AWST. Other explicit assessment-AI controls retain their existing separate boundary; this is not an account-wide monetary budget.

The semantic path preflights its request and token accounting allowance. It uses provider-reported usage when available and conservative request-byte/output/framing reservations when usage is absent. An observed overrun retains the response receipt and prevents subsequent requests; no hard monetary-cost guarantee is claimed. Receipts are retained before validating provider completion or usage.

The allowance was initially 8/8 and later reset naturally at 08:00 AWST. Two explicit bounded tests followed: synthetic case `6654be413c0635c69b75f9d1` / run `68e1933c319fae6901c6b26c39b28664` returned four actual receipts but failed validation; WA road case `a1fb847ed34449feaf43d1a0` / run `7282cf5dafa697ca8dc5196b1e71d833` completed with four actual Chief/Auditor receipts and an accepted exact-question answer citing `wa-road:350134`. It identifies road surface damage, the provider's Road open with caution field, retrieval time and explicitly null observation time. This establishes a bounded source-metadata review, not current road verification or complete operational research.

The final prompt uses facts-only wording without weakening the authority guard. Synthetic model prose is deliberately qualitative; quantities and financial results remain in typed authoritative tool artifacts. Numeric and spelled-number scenario prose is rejected rather than trusted through a fragile natural-language unit matcher. New paid cases assign Sentinel the original brief, without inheriting an unrelated environmental template. Custom acceptance questions cannot omit that original brief. Existing recorded cases retain their original definitions.

Automatic monitoring was restored at the same eight-attempt daily cap. The next ordinary source investigation `cbe06ee937687bee5ea2ad06fb5d39b7` completed with four receipts. At the captured checkpoint use was 3/8 and automation was waiting for changed evidence; counts are a snapshot, not a future guarantee. [Actual model evidence](../artifacts/chief-of-staff/lead/live-model-verification.json) preserves accepted and failed outcomes.

## Automatic post-run review

`ChiefMonitor` checks existing recorded completed/failed model outcomes every five seconds. It maintains a durable baseline, seen/disposition records, run-to-case mapping and an observer lease. Startup can queue the newest historical outcome; older baseline records remain identified as historical. Each check queues at most four new reviews and respects active-case capacity.

This observer performs post-run review and makes no fresh model requests. It cannot prove that the Chief approved a request before that request ran. It links historical receipts without charging them as new model calls, preserves original evidence and does not replay a failed paid attempt to obtain a more attractive result.

## Office and founder controls

The native Office uses ten backend-supported role positions, AtlasIQ wall branding, a supervisory area and an operational wall display. Working animation comes from actual current tasks. Original default-skin walking frames and brief interpolated movement can represent newly recorded assignments or handoffs; those handoffs are labelled as recorded activity and do not increase the current-working count. Selecting historical cases never drives current character work.

The interface offers a brief form, optional bounded paid mode, case selection, Run/Pause/Resume/Cancel, question coverage, tasks/revisions, review decisions, evidence, receipts and the recorded briefing. The supervisor-process badge is distinct from the selected case status. The coverage notice appears beside the acceptance matrix.

A cached-evidence recheck records revised case inputs and leaves the case paused until explicit Resume. A saved assessment ID is offered only for mining context. Pause stops new tasks; a model request already issued may still finish. Cancel stops subsequent operations where possible. Submission intent keys remain stable across failed retries to prevent duplicate cases.

Disconnected telemetry marks retained records stale and stops active motion. Reduced-motion preferences disable character movement by default. An explicit Enable office motion control overrides that preference only for the current page; no device setting changes. Characters and their name labels support keyboard selection. Upstream MIT/default artwork, NOTICE exclusions and bundled dependency licences remain packaged.

## API and source map

| Component | Source or endpoint |
| --- | --- |
| Durable supervisor | `corridor_lifeline/chief_of_staff.py` |
| Evidence/calculation executors | `corridor_lifeline/chief_tools.py` |
| Optional semantic model review | `corridor_lifeline/chief_ai.py` |
| Automatic post-run observer | `corridor_lifeline/chief_monitor.py` |
| Cached public projections | `corridor_lifeline/chief_view.py` and `office_state.py` |
| List/create cases | `GET/POST /api/v1/chief/investigations` |
| Case detail/events | `GET /api/v1/chief/investigations/{id}` and `/{id}/events` |
| Execution controls | `POST /api/v1/chief/investigations/{id}/control` |
| Cached-input recheck | `POST /api/v1/chief/investigations/{id}/input` |
| Office state | `GET /api/v1/office/state` |
| Native Office | `integrations/claude-office/`; compiled assets under `corridor_lifeline/dashboard_assets/office/` |

The existing gateway protects these APIs and Office assets. Writes retain same-origin/CSRF checks and strict request validation. Public case projections omit raw private context while exposing relevant coverage metadata. Opening telemetry does not initialise a worker, fetch providers or issue a model request.

## Verification checkpoint and remaining acceptance

The frontend owner ran TypeScript checking, the Vite build and **16 native frontend tests** successfully. Tests cover actual-state motion, ten distinct role positions, historical isolation, disconnected/cancelled/reduced-motion behavior, all 60 packaged walking frames, submission identity and mining-only assessment input. The 139-file source/asset manifest had zero mismatches at the final frontend check.

The final lead regression ran **426 backend tests successfully** with no skips. Existing frontend checks passed **26/26**, and the final native Office checks passed **16/16**. Syntax, OpenAPI drift and the offline corridor demonstration passed. The server and existing workflow worker were restarted on the private runtime without resetting usage or deleting history. Independent engine, shared-model boundary, API, projection, token preflight and observer checks are recorded in [the independent review](chief-of-staff-review.md) and `artifacts/chief-of-staff/review/`. Those fixtures do not establish another live provider execution.

| Acceptance item | Status at this checkpoint |
| --- | --- |
| Durable targeted revision, gap handling and bounded stopping | Implemented; behavioral and independent injected checks recorded |
| Shared paid authority, request identity, receipt retention and cancellation | Implemented; injected checks recorded; final combined suite passed |
| Semantic original-question/subquestion review | Real source-metadata Chief/Auditor run completed; synthetic model attempt remains rejected |
| Automatic historical/post-run review | Implemented and independently fixture-tested; no fresh paid requests |
| Ten-role branded Office and controls | Built; 16 native frontend tests pass |
| Final integrated browser journey, layout and animation capture | Desktop and 390px mobile checked; no page overflow or broken images; actual recorded handoff positions changed |
| Final screenshots for this increment | Captured in docs/screenshots/chief-*.jpg |
| Current-branch GitHub publication and CI | Published on main and Chief branch; both CI runs passed; see [release record](chief-of-staff-publication.md) |
| Hosted/cloud deployment, customer identities and PostGIS | Not implemented by this increment |

Browser checks exercised create, Pause, cached-evidence recheck (remaining paused), Resume and Cancel. The accepted road case and its recorded answer were inspected. An extension-owned QuillBot console rejection was observed; no application console error was returned. The temporary viewport override was reset. Screenshots show their actual captured active/idle states, not staged work. Existing global/Australian maps, feed provenance, synthetic continuity/financial calculations, human decisions and original corridor tools remain in scope for regression checks. Domain control, cloud hosting, source permissions and customer security remain separate release work; no DNS change or hosting purchase is implied.
