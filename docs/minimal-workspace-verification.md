# Minimal workspace and human-answer flow

12 December 2026, Australia/Perth. Implements the priority investigation flow from [the founder's minimal UI directive](AtlasIQ_Minimal_UI_Redesign_Prompt.md). Existing global intelligence and mining tools remain connected. This increment simplifies the shared navigation and rebuilds the investigation/office experience; it does not claim every legacy domain screen has been redesigned.

## Using the workspace

Open `/office/#overview`. Choose an attention item or New investigation. A case shows its question, status and next action; Findings, Sources and Activity have separate tabs. Select Answer questions, enter available facts or choose I don't know, then Save answers or Save and resume. Answers are recorded as user statements, not independently verified observations.

Partial saves remain paused until remaining questions receive an answer or an explicit unknown choice. Reopening the form restores saved values. A browser-session draft protects unsaved edits; durable saved answers remain in the server database. Revision conflicts preserve the user's draft and require reloading current case state. Retries bind to their exact submission intent.

An exhausted case keeps the answers and explains its limit. Start follow-up explicitly creates another linked, bounded case using saved statements and the original source capture times. It may consume a new paid attempt when paid analysis is selected, subject to the shared daily allowance. Existing receipts, counts and historical work are retained. No external operational action is executed by these controls.

Source retrieval/validation problems appear separately from questions about the user's shipment. Missing source identifiers are not fields the founder must invent. Supplying route details cannot establish operating conditions or safety where source coverage is absent.

## Feature destinations

| Existing capability | Destination |
| --- | --- |
| Attention items and recent cases | Overview |
| Chief questions, answers, findings, sources and review activity | Investigations |
| MapLibre/deck.gl map, source layers, regions and bookmarks | Map |
| Sites, resources, suppliers, shipments and dependencies | Operations |
| Branded animated characters, task state and character inspector | Office |
| Deterministic continuity, sensitivity and financial exposure | More tools → Continuity |
| Contingency comparison and recorded approval | More tools → Contingencies |
| Executive report and existing exports | More tools → Reports |
| Durable workflow editor and run history | More tools → Workflows |
| Source health and coverage | More → Sources |
| Model configuration, actual receipts and earlier job history | More → Model settings & agent records |
| Existing assessment-specific investigation | More tools → Assessment tools |

Map/operations pages retain their detailed tools under the simplified shell. Display options, cached coverage and recorded activity are collapsed by default. Deep-link routes remain available. No source provider or database platform was replaced.

## Backend changes

- Case detail includes `human_input` questions, revision, saved answers, system gaps and resume blockers, plus a bounded safe source projection.
- Existing `/api/v1/chief/investigations/{id}/input` accepts typed answer submissions, expected revision, submission ID and resume choice. Cached-evidence recheck stays compatible.
- SQLite stores attributed answer history and retry identities atomically. Changed inputs revise affected specialist tasks plus Auditor and invalidate affected acceptance results; unaffected outputs remain in history.
- Explicit `/followup` copies the case context and attributed statements into a distinct case. Capture timestamps are retained. The existing model bridge remains authoritative for paid requests and daily attempt accounting.
- Model context separates bounded user statements from canonical evidence IDs and records omitted statement counts. Old semantic coverage cannot establish acceptance of revised inputs.
- Authentication, origin/CSRF protection and existing model/cancellation controls are preserved. API contract regenerated and checked.

## Verification performed

The lead ran `python -m unittest discover -s tests -v`: **457 tests passed**, 13.556 seconds. This includes 16 new durable-answer/API regressions. Independently, the reviewer ran 97 Chief tests and additional authentication, strict validation, stale revision, idempotency and explicit follow-up probes. No provider or model request was needed.

The lead and frontend specialist verified **22 Office tests**, including six new state/answer regressions, plus TypeScript and Vite. **26 existing frontend checks** passed. Python compilation, script syntax, OpenAPI drift and the offline corridor demonstration passed. The build's existing runtime font-path notice remains; the gateway supplies that font.

Actual browser interaction against a separate temporary, explicitly labelled offline fixture verified:

- Three shipment question groups separated from a missing-source-identifier defect.
- Partial save, reload/prefill, unknown choices and corrected Save and resume.
- Resumed deterministic tasks, followed by a truthful source-limited stop rather than fabricated completion.
- Sources separated from user-provided facts and record timestamps.
- Inspector opened by character selection, Escape closure and no default permanent trace pane.
- Office artwork and characters with no broken images; fixed an upstream flex layout collision.
- Widths 390, 768, 1280 and 1440 without horizontal page overflow; contained office scene scrolling at narrow widths. Corrected the legacy icon-rail conflict. The mobile answer dialog stayed inside the viewport.

![Minimal overview, explicitly synthetic UI fixture](screenshots/minimal-overview.png)
![Answer dialog with persisted synthetic test input](screenshots/minimal-answer-dialog.png)
![Preserved virtual office](screenshots/minimal-office.png)

## Release and remaining limits

The initial reviewed runtime was published as GitHub `d180d7ac7ea99caea687982c67118409c1055b25`, exact tree `0375d55057ac4472e8132f917814b57cdb60d5de`; GitHub CI run 48973517932 passed. Render deploy `dep-dcejo97f3r2c73cv7vfg` reached live at 20:21 AWST. Authenticated read-back retained all 12 prior cases and the existing 8/8 daily usage. The real Tanzania case returned three user questions, one system evidence gap and 64 bounded source records. Actual native Mac WebKit login, overview, answer dialog and full office artwork were verified. Real user answers were not changed for testing. A subsequent presentation-only polish shortens automatic review row titles while retaining the original brief in Activity technical details.

Publish the reviewed source and compiled assets together. Update the existing Render service without provisioning another instance or changing DNS. Deployment resets normal login sessions; sign in again through the root workspace when needed. The existing Mac client loads the server UI and does not need a new DMG solely for this frontend update.

For rollback, redeploy the prior known code checkpoint. New fields/tables are additive; retain the database and answer audit history. Backup restoration remains a separate unverified operational gate. Verify cloud schema availability and native WebKit after deployment before claiming the new UI is live.

The classifier recognizes explicit missing-input defects from recorded reviews; it is not unrestricted semantic understanding. A new follow-up retains old evidence until the operator explicitly rechecks cached evidence. Current providers do not establish comprehensive Tanzania shipment conditions. Apple signing/notarization, enterprise identity, tenant isolation, PostGIS and the remaining master-stack scope remain outstanding.
