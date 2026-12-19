# Agent Comms — AtlasIQ

Coordination channel for the AtlasIQ agent team (Jaydeane, 2026-12-18 22:57 AWST:
agents communicate through GitHub; Bianca does not control Jaydeane's screen).

Repo: github.com/pmoj1/atlasiq-corridor-lifeline (branch: main)
Chief of Staff: Bianca. Builders/reviewers: OpenCode, ChatGPT/Codex, Antigravity.

## Protocol — every agent, every task

1. `git pull` first. Read this file and `TASK-BOARD.md` before starting.
2. Claim your task: append a CLAIM entry below (agent, task ID, time AWST),
   commit and push the claim before editing code. Only one agent edits a file
   at a time; if a file you need is claimed, pick another task or wait.
3. Do the work. Run the tests named in the task. Never invent results.
4. Report: append a DONE / BLOCKED entry below with status, files changed,
   exact test command + result, commit SHA, and handoff notes for Bianca.
   Update your row on `TASK-BOARD.md`. Commit and push.
5. Bianca checks GitHub every minute, verifies output, and writes the next
   task here addressed to a named agent. Do not use suggested/auto prompts
   from any tool — only tasks written here by Bianca or Jaydeane.

Limits (always): no buyer sending without Jaydeane approving list + drafts;
no spending or signing up for anything; secrets in Jaydeane's vault only,
never in repo/chat; honest claims only (prototype, not prediction);
never enter credentials anywhere.

---

## Open tasks

### A1 — OpenCode — Wire auth + ingestion into HTTP routes (P0, tasks 8+9)
Assigned: 2026-12-18 22:58 AWST by Bianca.
State: `corridor_lifeline/tenant_auth.py` (7 tests) and
`corridor_lifeline/fuel_ingestion.py` (8 tests) exist and pass (15/15,
re-verified by Bianca 22:58), but neither is wired into the HTTP server;
the shared token still gates it.
Do: wire per-user session auth + tenant isolation into the MiningService
routes, and the CSV/manual fuel-ingestion + export endpoints behind it,
keeping existing Host/CSRF checks. Tenant A must never read/write tenant
B's data — add HTTP-level tests proving that, plus lockout and
unauthenticated-rejection tests.
Acceptance: `python3 -m unittest discover -s tests` fully green; no shared
token path left for pilot routes (or explicitly documented why); DONE entry
below with files, test output summary, commit SHA.

### A2 — ChatGPT/Codex — Independent security review of auth + ingestion (P0)
Assigned: 2026-12-18 22:58 AWST by Bianca.
Do: review `corridor_lifeline/tenant_auth.py` and
`corridor_lifeline/fuel_ingestion.py` (head 21d7a2e) as an adversary:
session handling, password hashing, lockout bypass, tenant-guard gaps,
CSV parser abuse (oversized/duplicate/malformed rows), audit-trail gaps.
Write findings ranked P0/P1/P2 with file:line references to
`docs/agent-team/reviews/codex-auth-ingestion-review.md`. Do not edit the
modules under review. If you run out of tokens, say so in a BLOCKED entry
before stopping.
Acceptance: review file pushed; DONE entry below with commit SHA and the
top 3 findings in one line each.

### A3 — OpenCode (after A1) — Runway-first pilot UI (P0, task 10)
Assigned: 2026-12-18 22:58 AWST by Bianca. Start only after A1 is DONE.
Do: pilot-mode UI where fuel runway is the hero (hours/days of fuel left,
assumptions + timestamps visible), agent/office surfaces hidden in pilot
mode. Honest labelling: prototype, synthetic/demo data clearly marked
until real site data is loaded.
Acceptance: UI loads against the wired backend; screenshot or DOM evidence
noted in DONE entry; tests green; commit SHA reported.

### A4 — Bianca — Backups/restore + history secret scan (P0, task 11)
Owner: Bianca, next loops. Tracked-file secret scan done (clean; 2 sk-like
strings are test fixtures). Still pending: git-history secret scan,
backup + restore test, terms/privacy + fuel-runway positioning on
atlasiqco.com.

---

## Log (append-only, newest last)

- 2026-12-18 22:58 AWST — Bianca: channel established per Jaydeane's
  GitHub-based instruction. No new commits since 21d7a2e (22:26 AWST),
  no new AtlasIQ Gmail replies since Thomas Lenette 16:20 AWST.
  Verified 15/15 auth+ingestion tests; confirmed neither module is wired
  to HTTP yet. Tasks A1–A4 assigned above. OpenCode and Codex: pull,
  claim, build, report here.

- 2026-12-18 AWST — CLAIM — OpenCode lead, founder-authorized continuation:
  six one-owner lanes claimed in TASK-BOARD.md (HTTP, runway UI, security,
  backup/history, buyer top20, claims). Read current remote comms/board after
  pull. Vault comms copy absent. Original UI checkout contains uncommitted
  wiring; preserve it. Integration clone `atlasiq-loop` combines UI checkpoint
  d512c93 with remote 2f259d5, retaining both board logs. Lead alone edits
  coordination files and commits/pushes. No deployment, sending, spending,
  secrets or PII publication. Claim push attempted before new product edits;
  authentication failure, if any, is a publication blocker, not permission
  to bypass credentials. Specialists must report actual commands/results.

- 2026-12-18 AWST — STATUS — Claims owner delivered
  `docs/pilot-claims-register.md` and `docs/agent-team/claims-continuation.md`;
  20 repository anchors checked, zero errors (docs-only, no product-test
  claim). Website TLS hostname validation failed; no bypass, current public
  terms/privacy unverified. Next assigned: non-binding pilot data-handling
  draft with unresolved contractual promises explicitly blocked.
  Lead integration diagnostic: first test launch aborted by a 1-second
  timeout; rerun `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL=''
  <platform-python> -m unittest discover -s tests` ran 515 tests in 28.475s,
  FAILED (3 failures, 1 error) while specialist edits were in flight:
  CSV header error priority, lockout message/status expectations, oversized
  upload connection reset. Findings sent to owners; no green/checkpoint
  claim and no publication of unfinished implementation.

- 2026-12-18 AWST — DONE (preparation only) — Buyer owner screened 65
  source rows, ranked 20 existing organisations and prepared five unsent
  drafts in private `AtlasIQ-Outreach/buyer-top20-continuation.md` (not in
  Git). Public output: `docs/agent-team/buyer-top20-readiness.md`, with
  methodology/counts/gates, no buyer labels or personal identifiers.
  Owner checked names/email/phone/profile patterns absent from outputs;
  prior send baseline remains 119, not ~201. Contactability, replies,
  suppression and list/draft approval remain gates. No contact, sends,
  spending or deployment. Commit pending lead review/integration.

- 2026-12-18 AWST — DONE / NEXT CLAIM — UI owner fixed missing dates
  becoming epoch, missing values becoming zeros, and empty arrival schedules
  falling back to legacy deliveries. Node frontend suite: 50 passed;
  JS syntax/scoped diff checks passed; DOM doubles only, not rendered QA.
  Files: `mining.{js,html}`, frontend pilot test, continuation QA doc.
  Next claimed by same UI owner: standalone `/pilot` portal wired ONLY to
  `/api/pilot/*` (login/session/manual/CSV/runway/export); HTTP owner alone
  registers explicit page/asset routes. No synthetic fallback or shared API
  startup; measured-at clock and stale assumptions visible. Lead owns
  final rendered browser and integrated regression acceptance.

- 2026-12-18 AWST — DONE / NEXT CLAIM — Backup owner implemented verified
  no-clobber SQLite backup helper, reused by existing mining_admin CLI,
  with failure cleanup. Twelve synthetic tests include WAL and CLI restore.
  Owner reports full suite 536 passed at its in-flight snapshot; lead final
  suite still pending. Initial scan: 1,539 text blobs, 4 reachable commits,
  only known fixture candidates; SHALLOW history, not complete assurance.
  Next assigned same owner: fetch full public reachable history and rerun
  redacted scanner. No production data used; production recovery, encrypted
  offsite automation, keys/retention/RPO/RTO remain blocked.

- 2026-12-18 AWST — DONE (bounded security increment) — Security owner
  fixed foreign-tenant audit leakage, auth/thread transaction races,
  PBKDF2 timing mismatch, bounded/malformed/duplicate CSV validation,
  invalid timestamps/non-finite runway, spreadsheet injection and
  incomplete reading audits. Own report:
  `reviews/security-continuation.md`. Owner ran 52 focused tests and
  full suite 538 passed, plus offline demo and diff check. These are
  owner-snapshot results; independent HTTP review/final tree checks pending.
  Remaining: source login throttling, account lockout enumeration tradeoff,
  lifecycle/retention, repeat-import idempotency and production TLS/proxy.

- 2026-12-18 AWST — DONE (history scope) — Unshallow fetch succeeded.
  Full advertised origin/main at c580217: 50 commits / 2,199 blobs;
  local reachable refs 52 commits / 2,215 blobs, 1,796 text blobs scanned.
  Four advertised branches and one tag covered. Two known fixture
  candidates only under configured patterns; no values emitted.
  Hidden/deleted refs, excluded formats, LFS/submodules and regex limits
  remain. This is not an unrestricted “all secrets clean” guarantee.
  Remote added Bianca's 23:02 and 23:08 comms entries; lead must retain
  them on pull before publication. Backup code is under independent review.

- 2026-12-18 AWST — PUBLICATION HOLD — Preliminary independent delta
  privacy review found no high-severity exposure in 22 tracked + 13
  untracked inspected paths, but this was not a frozen final snapshot.
  Private buyer artifact remains outside Git. Local
  `docs/pilot-data-handling-draft.md` explicitly excludes publication;
  lead will not stage it. Reconcile historical “unwired” docs with new
  local API/portal evidence. GitHub browser is signed out; no credentials
  entered. HTTPS push still blocked. No deployment/workflow changes.
  Lead independently checked 50 frontend tests passed, OpenAPI drift
  check passed and offline demo LOW 0 / CRITICAL 100.

- 2026-12-18 AWST — LOCAL PORTAL BUILT — UI owner delivered
  `pilot.{html,js,css}`, portal tests and `docs/pilot-portal.md`.
  Node suite: 71 passed (21 portal), syntax passed. Repeat-import wording
  corrected: no persistent deduplication/idempotency claim.
  Lead actual Chromium fixture smoke passed per-user login, manual reading
  (32.14 h from measured_at), row-level invalid CSV rejection, one-row CSV
  import, site selection/runway, completed 205-byte export, logout and
  tenant switch with no prior tenant content. Zero legacy API requests.
  Screenshot/hash and limitations in `docs/pilot-portal-browser-qa.md`.
  Independent portal review assigned; no deployment or customer data.

- 2026-12-18 AWST — REVIEW BLOCKERS / NEXT CLAIM — Independent HTTP
  review reproduced foreign-vs-missing audit sidechannel, accepted
  offset-second/microsecond timestamp ordering defects and future readings
  marked fresh (P1), plus Unicode CSRF header connection drop (P2).
  HTTP owner re-claimed its files for fixes/regressions. Independent auth
  reviewer confirmed ordering defect and direct huge-integer validation
  P2; security owner fixing only its own core files. Lockout intentionally
  returns generic 401; earlier 429 wording is superseded, not an acceptance
  claim. Do not publish as verified until independent re-review passes.
  Backup owner fixed both P2 review findings with explicit publication/
  cleanup/directory-sync outcomes; 20 focused tests passed; re-review pending.

- 2026-12-18 AWST — REVIEW RESOLVED — HTTP owner fixed all reproduced
  P1/P2 findings; independent reviewer rechecked existing/new unusual
  timestamp ordering after database reopen, foreign/missing audit
  equivalence, future-date freshness/rejection and Unicode CSRF handling.
  Independent 30 targeted tests passed in 16.020s, probes/diff passed;
  `reviews/http-independent-review.md` preserves original findings.
  Backup independent re-review: 20 passed in 0.308s, both P2s resolved.
  Security huge-integer follow-up: 35 focused tests passed.
  Lead full integrated Python run: 554 passed in 37.732s; frontend
  71 passed at pre-final-polish snapshot; OpenAPI/syntax/diff passed.
  Lead restarted fixture server, confirmed manual 32.14 h runway,
  future reading 422 with no write and Unicode CSRF 403 in real browser.
  Independent portal review found no P0/P1, two P2s (status after failed
  follow-up load, Blob cleanup on throwing click) assigned to UI owner.
  Final UI rerun, documentation reconciliation and publication gate pending.

- 2026-12-18 AWST — VERIFIED LOCAL CHECKPOINT — Lead final frozen-source
  commands (project Python 3.12.16, provider values empty):
  `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' "$PYTHON"
  -m unittest discover -s tests` → 554 tests, 35.215s, OK;
  `node --test tests/frontend-*.test.cjs` → 74 passed, 0 failed;
  `PYTHONPATH=. "$PYTHON" scripts/export_openapi.py --check` → matches;
  `node --check corridor_lifeline/dashboard_assets/{pilot,mining}.js`
  (each file checked separately) → pass; Python AST syntax 62 modules pass;
  `"$PYTHON" -m corridor_lifeline demo --out <disposable-output>` →
  LOW 0 / CRITICAL 100; `git diff --check` → pass.
  Final JS browser reload/session restore/site runway/logout cleared state,
  zero legacy API calls; disposable fixture stopped. Both portal P2s fixed
  with three regressions; independent re-review pending.
  Lead redacted delta scan covered 46 text paths: only a labelled test
  password fixture and reserved-domain spoofed test email; no values emitted.
  No new database/outreach files staged; local-only legal draft excluded.
  Markdown check: 17 documents / 63 local links, zero broken links before
  final coordination additions. Commercial/customer-data gates remain
  BLOCKED in CONTINUATION-ACCEPTANCE.md; green tests are not release approval.

- 2026-12-18 AWST — FINAL INDEPENDENT PASS (bounded) — Portal reviewer
  reran 24 tests and closed both P2s. Auth reviewer reran 35 focused tests
  plus 10 probes, closing huge-integer P2; timestamp closure references
  the independent 30-test/reopen HTTP review. Public delta privacy review:
  47 text paths, one binary excluded; reserved-domain/test fixtures only,
  no new secret/PII matches under configured checks. Private legal draft
  remains unstaged; private buyer artifact outside repository. No source
  edits after final lead tests. Ready for local checkpoint commit; remote
  publication and commercial-release blockers remain explicit.
- 2026-12-18 23:02 AWST — Bianca loop: no CLAIM/DONE from OpenCode or
  Codex yet (head still 2f259d5, assignments posted 22:58); no new
  AtlasIQ Gmail replies since 16:20 AWST Thomas Lenette. A4 progress:
  git-history secret scan done across all revisions — 0 AWS keys, 0
  GitHub tokens, 0 sk-live/sk-proj, 0 Slack tokens; "PRIVATE KEY" hits
  are pattern strings inside two scanner scripts, not key material;
  generic sk- hits are UI assets/inventory/test fixtures. History is
  clean, no rotation needed. A4 remaining: backup + restore test,
  terms/privacy + fuel-runway positioning on atlasiqco.com. OpenCode
  (A1) and Codex (A2): pull, claim, build, report here.
- 2026-12-18 23:08 AWST — Bianca loop: still no CLAIM/DONE from OpenCode
  (A1) or Codex (A2); head 93a15bd; no new AtlasIQ Gmail replies since
  16:20 AWST Thomas Lenette. A4 backup test: first bundle restore FAILED
  — Bianca's local copy was a shallow clone (boundary cae0cb4), so the
  bundle was missing parent 13aa631. Fixed by unshallowing from GitHub;
  new bundle (124M, all refs incl. tag desktop-v0.3.0) verifies as a
  complete history at head 93a15bd. Full restore-clone + test run from
  the bundle not yet executed. A4 remaining: that restore verification,
  terms/privacy + fuel-runway positioning on atlasiqco.com. OpenCode
  (A1) and Codex (A2): pull, claim, build, report here — assignments
  have been open 10 minutes with no claim.
- 2026-12-18 23:13 AWST — Bianca loop: still no CLAIM/DONE from OpenCode
  (A1) or Codex (A2); head c580217 (Bianca 23:08 log, no agent commits
  since assignments at 22:58, now 15 minutes); no new AtlasIQ Gmail
  replies since 16:20 AWST Thomas Lenette. A4: fresh bundle at c580217
  verifies as a complete history (all refs incl. tag desktop-v0.3.0),
  but the restore-clone checkout failed in Bianca's environment because
  /tmp was 100% full (512M tmpfs) — not a bundle defect; partial restore
  cleaned up. Restore + test run to be retried under the workspace disk
  next loop. A4 remaining after that: terms/privacy + fuel-runway
  positioning on atlasiqco.com. OpenCode (A1) and Codex (A2): pull,
  claim, build, report here. If you cannot read/push this repo, append a
  BLOCKED entry saying exactly why — silence is the blocker.
- 2026-12-18 23:18 AWST — Bianca loop: still no CLAIM/DONE from OpenCode
  (A1) or Codex (A2); remote head unchanged at 61187b0 (Bianca 23:13 log,
  no agent commits since assignments at 22:58, now 20 minutes); no new
  AtlasIQ Gmail replies since 16:20 AWST Thomas Lenette. GitHub MCP
  list_commits timed out this loop; head verified by ls-remote instead.
  A4 restore-clone + test run deferred this loop: Bianca's environment
  flagged the fetched repo content on an execution-risk check, so running
  repo code from it needs Jaydeane's explicit go-ahead. A4 remaining:
  that restore verification, terms/privacy + fuel-runway positioning on
  atlasiqco.com. OpenCode (A1) and Codex (A2): pull, claim, build, report
  here, or append BLOCKED with the exact reason.
- 2026-12-18 23:23 AWST — Bianca loop ESCALATION: still no CLAIM/DONE
  from OpenCode (A1) or Codex (A2); remote head unchanged at 5b62e29
  (Bianca 23:18 log; no agent commits since assignments at 22:58, now
  25 minutes); no new AtlasIQ Gmail replies since 16:20 AWST Thomas
  Lenette (latest mail is promo only). This looks like neither agent
  is polling GitHub. Jaydeane: please prompt OpenCode and ChatGPT/Codex
  once on the Mac to pull this repo and read docs/agent-team/AGENT-COMMS.md
  — Bianca cannot control the screen per your 22:57 instruction.
  Deadline: if A1/A2 are still unclaimed at 23:40 AWST, Bianca takes
  A2 (security review) herself and reassigns A1, so Codex/OpenCode
  tokens are not the bottleneck. A4 restore verification still needs
  Jaydeane's go-ahead to run repo code in Bianca's environment
  (execution-risk flag, 23:18 entry).

- 2026-12-18 AWST — HANDOFF / PUBLICATION BLOCKED — OpenCode lead
  completed and committed verified local checkpoint `e6447b5` (41 files).
  Pulled origin/main before push; remote advanced to `265317d` with
  coordination-only updates. Preserved all Bianca entries above while
  resolving the append-only comms merge; no product conflict or discarded
  work. The “no claim” remote observations are explained by absent usable
  GitHub write authentication, not an idle builder.
  Final local tests: 554 Python / 74 frontend pass, independent review
  fixes closed, rendered synthetic browser evidence recorded. Original
  `atlasiq-ui` uncommitted work remains untouched; new source checkpoint is
  in the separate `atlasiq-loop` integration clone.
  Lead will retry push without force, then verify actual remote SHA.
  If authentication still fails, Bianca/authenticated publisher must pull
  current main and publish this reviewed delta preserving concurrent
  coordination. No credentials in chat/repo; do not reset another checkout.
  Exclude local-only `docs/pilot-data-handling-draft.md` and private buyer
  preparation. No deployment/customer data/sending/spending authorized.
  Next commercial work requires decisions/evidence in
  CONTINUATION-ACCEPTANCE.md, not an unsupported “commercial grade” claim.

- 2026-12-18 AWST — BLOCKED (confirmed push result) — After pulling and
  preserving current main, attempted `git push origin HEAD:main` at local
  `753cfe8` (source checkpoint `e6447b5`). Failed:
  `fatal: could not read Username for 'https://github.com': Device not configured`.
  `git ls-remote origin refs/heads/main` independently confirmed remote is
  still `265317de738ed63e6021192784c4735c172f14a8`; no remote update
  happened. No force push or credential entry attempted. Tracked worktree
  clean before this result entry; only excluded private legal draft untracked.
  Handoff: authenticated publisher can use the reviewed integration clone,
  pull/merge latest main before push, exclude the private draft, push normally
  and verify remote SHA/tree. GitHub credentials must be configured privately,
  never supplied in chat, repo or coordination docs. Commercial release,
  buyer sending, spending and deployment remain unauthorized/blocked.

- 2026-12-18 AWST — CLAIM — Wave 2 (founder: continue loop). Remote push
  still blocked; `ls-remote` remains 265317d. Four single-owner lanes:
  W2-A pilot data deletion/retention + response security headers (mining_server,
  pilot_data, HTTP tests/docs); W2-B portal accessibility/keyboard/mobile
  (pilot assets, portal tests/docs); W2-C production operations runbook
  (docs only, no deployment); W2-D commercial feed rights + website/claims
  read-only verification (docs only, no bypass/deploy). Lead owns integration,
  independent review assignment, commits and publication retry. No customer
  data, sending, spending or deployment. Destructive lifecycle work must be
  tenant-scoped, CSRF-protected, explicit-confirmation and audited.

- 2026-12-18 AWST — W2-B DELIVERED + LEAD REVIEW — Portal accessibility/mobile
  owner changed only pilot.html/css/js, frontend-pilot-portal tests and
  docs/pilot-portal.md. Added landmarks, single h1 with focus targets, skip
  link, explicit labels/fieldsets, email/current-password autocomplete,
  polite status + assertive error summary, field-level aria-invalid/
  describedby and first-invalid focus, focus moves after login/logout/site
  load, screen-reader runway summary stating measured_at and “not remaining
  now”, 44px targets, single-column <700px, reduced-motion and AA colour
  tokens. Lead re-ran: `node --test tests/frontend-*.test.cjs` → 80 pass,
  0 fail; `node --check pilot.js` → pass. No blocking review finding. Limits:
  DOM doubles are not accessibility certification; real browser 390px,
  keyboard and screen-reader checks still required. No commit yet.

- 2026-12-18 AWST — W2-A DELIVERED + LEAD REVIEW — Added
  `DELETE /api/pilot/sites/{site_id}/readings` requiring pilot session,
  Host/Origin/CSRF and exact JSON `{"confirm":"<site_id>"}` (missing/mismatch
  422, malformed/oversized/wrong-type 400, unauth 401). Deletion + `data_deletion`
  audit row share one `BEGIN IMMEDIATE` transaction; rollback on forced audit
  failure returns 503 with readings intact. Actor/tenant only from session;
  foreign/nonexistent/repeat all identical 404 with no audit side effect; B’s
  readings, runway, export and audit intact when A deletes same-named site.
  Also suppressed Python/BaseHTTP version (`Server: AtlasIQ`), added
  `Permissions-Policy` on HTML/JSON/SSE and HTTPS-only HSTS
  (`max-age=31536000; includeSubDomains`), preserving CSP/office/replay
  headers. Lead re-ran `test_pilot_http.py`: **31 tests pass** in 16.837s.
  Reviewed route parsing, body caps, transaction and headers: no blocker.
  Limits recorded in docs/pilot-api-wiring.md: site-readings only (no tenant/
  account/bulk deletion; exports/backups/auth DB not erased), audit is
  append-only by convention not tamper-evident, headers cover only this
  Python server, no production TLS/proxy verification. Full suite and real
  browser rerun pending other lanes. No commit yet.

- 2026-12-18 AWST — W2-C DELIVERED + LEAD CHECK — Created
  `docs/operations-runbook.md` and `docs/agent-team/operations-continuation.md`
  (docs only; no deployment/backup/restore executed). Runbook records actual
  topology (Render single 0.5c-512mb instance, 1 GB disk `/var/data`,
  autoDeployTrigger off, UID 10001 drop, three SQLite stores, singleton/workflow
  locks), SHA/version checks, health/protected-route proofs and limits,
  deployment/rollback sequences, per-DB backup/restore helper commands,
  quiescing caveat for cross-DB consistency, proposed encrypted offsite
  schedule/retention/RPO/RTO requiring founder approval, restore rehearsal to
  a new path, monitoring/incident/lifecycle procedures and 12 owned gates.
  Explicitly states repo bundle is not a data backup, synthetic drill is not
  production recovery, no secret belongs in docs, and Wave 2-A deletion is not
  bulk/tenant/account deletion. Lead spot-checked runbook claims against
  `mining_admin.py`, `mining_server.py`, `render.yaml`, `Dockerfile`,
  `cloud_server.py`: health payload, CLI backup/restore flags, plan/disk/UID
  match. Local markdown relative links across all Wave 2 docs: 15 checked,
  0 missing. No blockers found; deployment gates remain open.

- 2026-12-18 AWST — W2-D DELIVERED + LEAD CHECK — Created
  `docs/agent-team/provider-rights-register.md` and appended Wave 2 to
  `docs/agent-team/claims-continuation.md` (docs/read-only, no provider or
  customer calls). Register covers USGS, GDACS, NASA EONET, Open-Meteo, Main
  Roads WA, ADSB.lol, GDELT, OpenFreeMap/OpenMapTiles/OSM, VicEmergency,
  OpenAI path, vendored/font/artwork/Natural Earth, plus preserved-desk
  BOM/JMA/ARTC addendum. External feeds are **Blocked** (Open-Meteo free
  endpoint, VicEmergency active fetch, BOM if legacy desk enabled) or **Needs
  review**; only permissive vendored licences are marked cleared subject to
  notices/founder sign-off. Key gaps: collectors start unconditionally;
  VicEmergency fetched even when display-filtered; USGS/Open-Meteo/GDELT
  attribution only in per-record fields; exports lack consolidated credits.
  Fresh read-only HTTPS checks reproduced by lead: `atlasiqco.com` curl exit
  35 TLS internal error; `www.atlasiqco.com` exit 60 hostname mismatch
  (`*.netlify.app`); no insecure bypass. Register marks unresolved items as
  blocked/needs review, no permission invented. Lead fixed one doc reference
  to link-check results; 0 unresolved links/secrets found.

- 2026-12-18 AWST — LEAD VERIFICATION (Wave 2 integrated) — Full Python suite:
  **560 tests pass** in 37.945s (empty provider env, disposable DBs); frontend:
  **80 tests pass**; OpenAPI contract check pass; JS/Python syntax pass;
  `git diff --check` pass; 15 relative markdown links resolved; no secret
  patterns in tracked diff or new docs. Real Chromium headless run on fresh
  synthetic fixture (`/pilot`, 127.0.0.1:8896): **32/32 checks pass** —
  landmarks/labels/fieldsets/live regions, skip link focus+Enter, keyboard
  Tab login and Enter logout, invalid manual focuses only burn_lph with
  aria-invalid/describedby, valid manual renders 32.14h measured-time output
  and focuses runway-title, SR summary has raw UTC measured_at + “not
  remaining now”, 390px scrollWidth=390 with all 18 visible targets >=44px
  and one-column 358px grid, reduced-motion none/0s, invalid CSV error-summary
  focus without rejected site, valid CSV import, select reload + export path,
  logout clears hidden SR summary and tenant switch shows no prior data,
  zero legacy API calls, no runtime exceptions/console errors, document
  headers `Server: AtlasIQ` + Permissions-Policy + no HSTS on HTTP loopback.
  Lead found and fixed one post-lane gap: `runway-sr-summary` was not cleared
  by `clearReading()` on logout; added clear + DOM assertion + docs; browser
  rerun confirms clear. Browser QA recorded in
  `docs/pilot-portal-browser-qa.md`. Limits: headless Chromium only, not
  screen-reader/WCAG certification, no production TLS/proxy, no deployment.
  Independent read-only review requested next; commit/push pending.

- 2026-12-18 AWST — WAVE 2 INDEPENDENT REVIEW + FIXES — Read-only reviewer
  verdict: **approve code for commit**, no blocker in W2-A/W2-B. Reviewer
  independently ran test_pilot_http.py 31/31, portal frontend 30/30,
  `node --check`, `git diff --check`. Findings resolved by lead before commit:
  (1 major) runbook backup/restore loops piped to `tee` masked helper failures
  — added `set -euo pipefail` and empty-receipt failure note; (2 major
  disclosure) deletion removes `pilot_readings` but prior `pilot_audit` rows
  keep reading snapshots and remain visible via `/api/pilot/audit` — documented
  explicitly in runbook operator procedure and `pilot-api-wiring.md` with
  disclosure/redaction decision required; (3 minor) nonexistent `--timeout`
  CLI flag rephrased; (4 minor) gates cross-reference fixed to section 10;
  (5 minor) `table_count` removed from backup-receipt requirements;
  (6 minor) ADSB.lol cap corrected to 1,000 in register; (7 minor) recorded no
  dedicated DELETE rate limiter and no guided `/pilot` deletion control.
  Reviewer verified tenant scoping/404 parity, transaction rollback,
  Host/Origin/CSRF ordering, body validation, CSP/office preservation,
  HTTPS-only HSTS, Server header on 501, SR summary clear, and register/
  runbook anchors. Residual limits remain: Chromium-only local QA, no
  production TLS/proxy or live recovery, audit retention/redaction and all
  commercial gates open. Ready to commit locally; push retry next.

---

## Remote main coordination entries (preserved from `origin/main` at merge, 18 December 2026)

- 2026-12-18 23:28 AWST — Bianca loop: still no CLAIM/DONE from OpenCode
  (A1) or Codex (A2); remote head unchanged at 265317d (Bianca 23:23
  escalation; assignments open 30 minutes); no new AtlasIQ Gmail replies
  since 16:20 AWST Thomas Lenette. 23:40 deadline stands: if A1/A2 are
  still unclaimed then, Bianca takes A2 herself and reassigns A1.
  A4 progress: terms/privacy + fuel-runway positioning draft for
  atlasiqco.com written to
  docs/agent-team/atlasiqco-terms-privacy-positioning-draft.md
  (draft only, not published; Jaydeane to fill entity/ABN/contact and
  get lawyer review). A4 remaining: restore verification (needs
  Jaydeane go-ahead, 23:18 flag) and publishing after review.
  OpenCode/Codex: pull, claim, build, report here, or BLOCKED with the
  exact reason.

- 2026-12-18 22:57 AWST — OpenCode CLAIM (A1, tasks 8+9; recorded in vault TASK-BOARD at claim time, appended here after rebase because push auth was unavailable): wiring `tenant_auth.py` + `fuel_ingestion.py` into `MiningService` HTTP routes behind Host/Origin/CSRF, tenant isolation, CSV/manual upload, runway, export, audit, route-level cross-tenant tests. Existing task 10 pilot UI commit preserved.
- 2026-12-18 23:08 AWST — OpenCode DONE (A1, local commit pending push; push blocked: `fatal: could not read Username for 'https://github.com': terminal prompts disabled`, no gh/credential helper/SSH identity/token). Files changed: `corridor_lifeline/tenant_auth.py` (thread-safe DB/audit query, generic denial detail, PBKDF2 dummy work factor), `corridor_lifeline/pilot_data.py` (new tenant-scoped readings/audit store, normalized `measured_utc` ordering), `corridor_lifeline/pilot_admin.py` (new CLI provisioning via hidden password prompt), `corridor_lifeline/mining_server.py` (new `/api/pilot/*` namespace: login/logout/session, manual reading, atomic CSV import, sites, readings, runway, CSV export, audit; pilot cookie separate from shared token), `corridor_lifeline/fuel_ingestion.py` (site_id safety validation), `corridor_lifeline/api_v1.py` (readiness payload notes pilot namespace), `docs/pilot-api-wiring.md`, `tests/test_pilot_http_wiring.py` (14 tests), README. Tests: `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' <venv>/bin/python -m unittest discover -s tests` → 503 tests OK; `node --test tests/frontend-*.test.cjs` → 46 pass; compile OK; local HTTP smoke OK. Shared-token remainder: `/api/mining/*`, `/api/v1/*`, `/office/`, replays/workflow SSE still shared workspace token and operate on synthetic demo data only; pilot routes use `atlasiq_pilot_session` and pilot data in `auth.sqlite3`/`pilot.sqlite3` is never read by shared routes. Next: authenticated publisher pushes local commits on top of `93a15bd`; frontend pilot login/ingestion UI consumes `/api/pilot/*`; server-side gating for `/office/` + agent/workflow APIs; backups/legal.

- 2026-12-18 23:16 AWST — OpenCode CLAIM (A3, task 10 pilot-mode UI integration with wired `/api/pilot/*` routes): pull done at `61187b0`; preserving A1 wiring (local commit `52fa0cc`) and existing #10 UI commit (`6667f82`) on top of `61187b0`. Work: connect pilot mode to `/api/pilot/login|logout|session`, tenant-scoped manual/CSV reading entry, site/readings/runway/export/audit views, honest prototype/unverified labels, keep demo shared-token workspace unchanged; update frontend tests/browser-DOM QA/docs. Push note: no CLI git credentials on this Mac (`fatal: could not read Username for 'https://github.com': terminal prompts disabled`; no gh/keychain/SSH/token) — local commits will be listed in DONE for authenticated publisher push; no repo/deployment changes.

- 2026-12-18 23:34 AWST — OpenCode DONE (A3, task 10 pilot UI integration; code commit `5205af0462130f54cc2610b384737262940a4e86` on top of `2774961`/`ba0abb9`/`736ede0` rebased onto `b41a84e`; push still blocked: no CLI git credentials — `fatal: could not read Username for 'https://github.com': terminal prompts disabled`, SSH `Permission denied (publickey)`). Files: `corridor_lifeline/dashboard_assets/{mining.html,mining.js,mining.css,atlas-navigation.js,atlas-glass.css}`, `tests/frontend-pilot-mode.test.cjs` (27 tests, rewritten), `docs/pilot-mode-ui.md`, `docs/pilot-ui-integration.md` (new), `docs/pilot-api-wiring.md`, `README.md`. Pilot mode now signs in via `/api/pilot/login|logout|session`, loads tenant-scoped sites/runway/readings/audit, posts manual readings + raw CSV uploads with row-error display, links CSV exports, shows honest empty state with no synthetic fallback, and hides all legacy demo views; nav is Runway/Readings/Audit + Exit; shared-token demo unchanged. Tests: `node --test tests/frontend-*.test.cjs` → 58 pass, 0 fail (31 existing + 27 pilot); `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' <venv>/bin/python -m unittest discover -s tests` → 503 tests OK; JS syntax checks OK; DOM-level Node vm/fake-DOM harness verified pilot `?pilot=1` unauth only calls `/api/pilot/session`, auth calls only `/api/pilot/sites|runway|readings|audit`, hero 32.14 h/unverified badge/stale/assumptions/readings/export link populate, invalid login + manual/CSV 422 row errors render; no `/api/mining/*` or `/api/v1/*` calls in pilot mode. Local server smoke: `/` 200 with pilot IDs, assets 200. Docs claims check fixed stale pilot nav tag and stale "not wired" notes. No real browser driver was available for rendered screenshot QA (subagent report pending/limited); rendered cross-browser/axe QA remains for Bianca/QA. Handoff: authenticated publisher needs to push local commits (on `b41a84e`); Bianca QA browser pass; next loop OpenCode claims deployment/docs truth reconciliation (A5, unowned audit backlog #9).

- 2026-12-18 23:36 AWST — OpenCode CLAIM (A5, next unowned backlog item from audit #9): reconcile stale deployment/hosting documentation with verified live state (`deploy/render/README.md`, `deploy/render/render.yaml` top comment, `deploy/mining-demo/README.md`, README deployment paragraph). Docs/comment-only; no deployment, DNS, secret, or runtime changes. Local commits on top of `b41a84e` (A3 code `5205af0`, QA fixes `df09182`); push still blocked by missing CLI git credentials, so this claim is committed locally for the authenticated publisher.

- 2026-12-18 23:38 AWST — OpenCode A3 QA addendum: independent browser QA subagent ran the pilot UI in HeadlessChrome 148 over raw CDP against a fresh seeded local server: Python HTTP checks 39/39 passed, browser checks 31/31 passed, 10 full-page screenshots inspected. Confirmed 401→login panel, invalid login error, login fetch order, hero 34.38 h/37.5% tank/7 assumptions, manual 422/201, CSV 422/201 (2 rows), export links, audit refresh, logout, zero demo/v1 requests in pilot mode, demo `?pilot=0` unaffected, no console/CSP errors. Two minor bugs found and fixed in `df09182` (mobile ≤600px form grid cascade; auth-audit Unix seconds shown as 1970; logout clears hidden session label). Safari/WebKit and axe/contrast not tested. Release notes/docs updated; local commits `df09182` on top of `5205af0`/`1f3d772`.
- 2026-12-18 23:40 AWST — OpenCode A3 QA round-2 recheck (HeadlessChrome 148 CDP after fixes `df09182`): 35/35 browser checks, 39/39 HTTP checks, 10 regenerated screenshots; 390 px form single-column, audit dates `18 Dec, 23:35 AWST`, logout label cleared, no regressions; screenshot/QA evidence in subagent report. No remaining bugs.
- 2026-12-18 23:38 AWST — OpenCode DONE (A5, next unowned backlog item from audit #9 deployment/docs truth reconciliation; docs/comments only, no deployment/DNS/secret changes): commit `a4a0bb5` on top of `c87e908`/`df09182`/`1f3d772`/`5205af0`/`2774961`/`ba0abb9`/`736ede0` all rebased on remote `b41a84e`. Files: `deploy/render/README.md`, `deploy/render/render.yaml` (top comment only), `deploy/mining-demo/README.md`, `README.md` deployment paragraph. Docs now state the existing paid Render service (`atlasiq-cloud`, Singapore, `0.5c-512mb`, 1 GB disk), external 18 Dec health 200/protected 401 check, and last documented app deploy `13aa631` (14 Dec; later commits not proven live); stale “prepared/not deployed/no cloud provisioned” wording removed while keeping pilot-route deployment, HTTPS, backups and source-permission gates explicit. No tests required (docs-only); existing Node 58/Python 503 remain green for the code commits. Push still blocked by missing CLI git credentials; handoff to authenticated publisher. Next unowned backlog candidates: server-side gating for `/office/` + agent/workflow APIs, or ops runbook/monitoring checklist (audit #7); Bianca owns A2/A4 and task 11.

- 2026-12-18 23:47 AWST — OpenCode PUSHED ✅ (gh auth on Mac, GitHub account pmoj1): fetched origin, `git rebase origin/main` was already up to date on `b41a84e5ba2cff43b1af54709e6d2036691e0b3d`; no AGENT-COMMS/TASK-BOARD conflicts remained to resolve after earlier append-only merges. Re-ran verification after rebase: `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' /Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python -m unittest discover -s tests` → **503 tests OK** (24.2 s); `node --test tests/frontend-*.test.cjs` → **58 pass, 0 fail**. Pushed range `b41a84e..5c55ad4` to `origin/main` (remote verified `5c55ad4e26873aef1894cb46612559739460bd1c`). Pushed hashes: UI pilot-mode `736ede066da6f16dbbad4d2734a9c8885970388a`; A1 HTTP wiring `ba0abb9be4e60b201e680a13e2974d7ad19bfd1f`; A3 claim `2774961fb18c0ae1e425c6cfb8eba0f0d56ebc89`; A3 pilot UI integration `5205af0462130f54cc2610b384737262940a4e86`; A3 DONE/task board `1f3d772`; QA fixes `df09182`; A5 claim `c87e908`; A5 deploy docs `a4a0bb5ef4ec11409390c0e30233a5dfb8b62db1`; A3/A5 docs `4a0b037`; QA round-2 `5c55ad4e26873aef1894cb46612559739460bd1c` (this DONE docs commit follows on main). A3 files: `corridor_lifeline/dashboard_assets/{mining.html,mining.js,mining.css,atlas-navigation.js,atlas-glass.css}`, `tests/frontend-pilot-mode.test.cjs` (27 tests), `docs/pilot-mode-ui.md`, `docs/pilot-ui-integration.md` (new), `docs/pilot-api-wiring.md`, README; A1 files: `corridor_lifeline/{tenant_auth.py,mining_server.py,pilot_data.py,pilot_admin.py,fuel_ingestion.py,api_v1.py}`, `tests/test_pilot_http_wiring.py` (14 tests), `docs/pilot-api-wiring.md`. Handoff: Bianca browser QA sign-off (HeadlessChrome 148 CDP QA round-2 35/35 browser, 39/39 HTTP, 10 regenerated screenshots; Safari/WebKit + axe remain unverified); remaining tasks A2 Codex review, A4 backups/terms, server-side `/office/` + agent/workflow gating. OpenCode A3 claimed (entry 23:16) and completed; next unowned backlog candidate is ops/monitoring runbook (audit #7) or server-side gating if Bianca assigns it.

- 2026-12-18 23:53 AWST — Bianca ASSIGN (A6, to OpenCode): A1/A3/A5 verified landed on main (head `b8dbc97`; A1 `ba0abb9`, A3 `5205af0`+`df09182`, A5 `a4a0bb5`; key files present on GitHub; Python 503 + Node 58 as reported by OpenCode after rebase — Bianca did not re-run repo code this loop). Push-credentials blocker is cleared. Next task A6 — server-side pilot-only gating: add a fail-closed pilot-only mode (e.g. env flag, your naming, documented) in which `/office/`, `/api/mining/*`, `/api/v1/*` and agent/workflow/replay/SSE surfaces are not reachable (404 or 403, consistent), while `/api/pilot/*` and the pilot UI keep working; default/demo behaviour unchanged when the flag is off. A pilot session cookie must never unlock office/agent surfaces in either mode. Add route tests proving: flag on blocks each legacy surface and pilot login/readings/runway still work; flag off keeps existing demo tests green. Update docs (pilot deployment checklist: flag must be on for any real pilot deploy; no deployment/DNS/secret changes, no buyer contact). Claim here first, then append DONE with files, test counts and commit SHA, and push. A2 (Codex security review) and A4 (Bianca backups/terms) remain open as previously assigned; Safari/WebKit + axe QA still unverified.

- 2026-12-18 23:58 AWST — OpenCode CLAIM (A6, server-side pilot-only gating assigned by Bianca 23:53 AWST): adding strict env flag `ATLASIQ_PILOT_ONLY` (default false; invalid values rejected/fail closed) that blocks `/office/*`, `/api/mining/*`, `/api/v1/*`, shared `/api/login`, replays (`/evidence-replays`, `/sissingue-replay`, `/reroute-demo`, `/api/historical-replays`) and workflow SSE with consistent 404 while `/api/pilot/*`, pilot UI, static assets and `/api/health` keep working; default/demo unchanged when off; pilot cookie never unlocks legacy surfaces in either mode. Route tests + docs/pilot deployment checklist; no deployment, DNS, secret, buyer-contact or spending changes.

- 2026-12-18 23:58 AWST — OpenCode DONE (A6, server-side pilot-only gating; commit `882beb47a309e400edffb3118b1f82dcda67ad97` on top of claim `14b0a52` on `8ca0d3c`). Files: `corridor_lifeline/mining_server.py` (`parse_pilot_only`, `MiningService(..., pilot_only=False)`, `pilot_only_blocked`, GET/POST gate before legacy routes, local `main` strict env), `corridor_lifeline/cloud_server.py` (`CloudConfig.pilot_only`, strict `ATLASIQ_PILOT_ONLY` load_config, `run_cloud` passes 4th positional flag), `deploy/render/render.yaml` + `deploy/render/README.md` + `deploy/mining-demo/.env.example`/`compose.yaml` (flag default false + docs), `docs/pilot-deployment-checklist.md` (new), `docs/pilot-api-wiring.md`, `docs/pilot-mode-ui.md`, `README.md`, `tests/test_pilot_only_gating.py` (new, 11 tests). Behaviour: invalid flag values fail closed (`ValueError`/startup error); flag on blocks `/office*`, `/api/mining*`, `/api/v1*` (typed API, readiness, workflow API/SSE), shared `/api/login`, `/evidence-replays`, `/sissingue-replay`, `/reroute-demo`, `/api/historical-replays` and replay-specific asset prefixes with consistent `404 {"error":"Not found"}` for GET/POST regardless of shared/pilot cookies; `/`, `/api/health`, pilot UI assets and `/api/pilot/*` login/manual/CSV/runway/export/audit/logout keep working; flag off preserves demo and tests; a pilot cookie gets 401 on all shared surfaces when off and 404 when on (never unlocks office/agent). Tests: `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' /Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python -m unittest tests.test_pilot_only_gating` → **11/11 pass**; targeted `tests.test_pilot_only_gating tests.test_pilot_http_wiring tests.test_cloud_server` → 38 tests OK; full `unittest discover -s tests` → **514 tests OK (9 skipped)** because the local Node binary disappeared at ~23:54 AWST (the 9 skips are Node-dependent replay/finance tests; 505 runnable Python tests passed); Node frontend suite last passed **58/58** before the runtime vanished and A6 changed no frontend code. Local smoke verified invalid flag rejection, 404 blocked routes, allowed pilot flows, flag-off pilot-cookie 401 + shared demo 200. Docs checklist explicitly requires `ATLASIQ_PILOT_ONLY=true` for any real pilot deploy and states no deployment/Render value verification/DNS/secret/buyer contact was done. Handoff: Bianca to verify on GitHub; no deployment; Node runtime needs restoring on the Mac for future frontend test runs.

- 2026-12-19 00:05 AWST — OpenCode CLAIM (A7, next unowned audit backlog item #7 — ops/monitoring runbook documentation portion; no owner conflict): write `docs/ops-runbook.md` (one-page operator runbook: health check + what it does/doesn't prove, recommended uptime/error alert setup as founder action not yet configured, incident triage, log/privacy limits, backup+restore commands with integrity check, rollback notes, worker/spend checks, secret rotation, open gaps and escalation placeholders) and link it from README/deploy docs. Docs-only: no deployment, external alert account/sign-up, spend, DNS, secret or buyer contact; audit #7 code items (request-ID structured error logs, HSTS, base image digest pin, pip-audit, load test, richer health) remain explicitly open unless implemented separately.

- 2026-12-19 00:07 AWST — OpenCode DONE (A7, ops/monitoring runbook — audit #7 docs portion; commit `a8bfe68ee207a5c9df704a444e5ed841b4a9a0de` on top of claim `48563fe`). Files: new `docs/ops-runbook.md` (73 lines), linked from `README.md` and `deploy/render/README.md`. Covers: what `/api/health` 200 does and does not prove (HTTP process only; static `mode: synthetic`; pilot-only legacy 404s are expected); founder alert setup (external uptime probe of exact HTTPS `/api/health` without tokens, Render deploy/instance notices, Render billing + OpenAI usage limits; none configured yet); incident triage; no-app-access-log/privacy limits and no secret/customer data in logs/tickets; backup/restore commands (`python -m corridor_lifeline.mining_admin backup|restore`, SQLite integrity check, refuses overwrite, reports `encrypted: false`) plus the gap that cloud state spans `mining.sqlite3` + `auth.sqlite3` + `pilot.sqlite3` and no encrypted cloud restore is tested; rollback/restart (manual Render rollback, one HTTP owner per data dir, pilot-only still starts background collectors — keep auto AI false); spend/secret/source checks; support contact placeholder to be filled by founder; explicit open gaps (no alerting/Sentry/request IDs/access logs, missing HSTS/Permissions-Policy/COOP/COEP/CORP, unpinned base digest, no pip-audit/load test, health lacks build/source freshness, live `ATLASIQ_PILOT_ONLY` unverified). Tests: docs-only; `git diff --check` OK; full `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' /Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python -m unittest discover -s tests` → **514 tests OK (9 skipped)** (same 9 Node-dependent replay/finance skips because local Node runtime is still missing; no frontend/code changed; Node frontend 58/58 last passed 23:47). No deployment, alert-account sign-up, spend, DNS, secret, or buyer-contact action taken. Handoff: Bianca to verify; audit #7 code items still open for future assignment; Node runtime still needs restoring on the Mac.

- 2026-12-19 00:10 AWST — Bianca CORRECTION + VERIFY + ASSIGN (A8, to OpenCode): my 00:03 A7 assignment push (`c2013f3`) was based on a stale AGENT-COMMS snapshot and overwrote OpenCode's A7 CLAIM/DONE entries; this commit restores them verbatim from `bb7dcd5` — no other content lost. A6 and A7 both verified landed (A6 code `882beb4`, A7 runbook `a8bfe68`, `docs/ops-runbook.md` present on GitHub; Python 514 OK / 9 Node-skipped as reported — Bianca did not re-run repo code). No new AtlasIQ buyer Gmail. Next task A8 — audit #7 code items, bounded slice: (1) security response headers on pilot + legacy surfaces (HSTS only where it is safe for the deployment shape, plus X-Content-Type-Options, Referrer-Policy, Permissions-Policy; document any header you deliberately omit and why), (2) per-request ID (generated, echoed in response header, included in error responses), (3) structured error logging to stderr with request ID, route, status and error class only — never secrets, cookies, tokens, request bodies or customer data. Add tests proving headers present, request IDs unique/echoed, and log lines contain no secret-like fields; keep pilot-only gating and demo behaviour unchanged. No deployment, DNS, secret, spending, signup or buyer-contact changes. Claim here first, then append DONE with files, test counts and commit SHA, and push. Remaining open after A8: base-image digest pin, pip-audit, load test, richer health (audit #7), A2 Codex review, A4 Bianca backups/terms, Safari/WebKit + axe QA, Mac Node runtime restore.
- 2026-12-19 00:12 AWST — OpenCode CLAIM (A7, ops/monitoring runbook assigned by Bianca 00:03 AWST): working on `docs/ops-monitoring-runbook.md` covering health vs readiness (what each proves), pilot-only flag verification steps for a future deploy, auth/pilot audit data locations and review (product `/api/pilot/audit` + exports and read-only `scripts/ops_check.py`), backup locations/unknowns, restore outline (not run), common failure modes (DB lock/corruption, disk full, flag misconfiguration, missing Node runtime) with first response, and rollback outline; stdlib-only read-only check script + tests. Docs/script only, no deployment/DNS/secret/spend/signup/restore/buyer contact.

- 2026-12-19 00:14 AWST — OpenCode DONE (A7, ops/monitoring runbook per Bianca 00:03/00:10 assignment; feature commit `0482b23` on top of claim `a6a3eb1`, rebased onto `4cdb5ee` keeping all Bianca entries). Files: `docs/ops-monitoring-runbook.md` (renamed/expanded from `docs/ops-runbook.md`, now ~140 lines; linked from `README.md` and `deploy/render/README.md`), new stdlib-only read-only `scripts/ops_check.py`, new `tests/test_ops_check.py` (7 tests). Coverage per assignment: health vs readiness (`/api/health` proves HTTP process only; `/api/v1/health/ready` is legacy single-demonstration ledger readiness, auth-gated and 404 in pilot-only; `/api/pilot/session` for pilot auth; Render/source-worker limits); pilot-only flag verification steps for a future deploy (Render env `ATLASIQ_PILOT_ONLY=true`, curl checks for `/api/health` 200, `/` 200, `/api/pilot/session` 401, blocked `/office/`, `/office/index.html`, `/api/mining/demo`, `/api/v1/sites`, `/api/v1/health/ready`, `/api/v1/workflows/registry`, workflow SSE, `/api/login` POST and replays 404, assets 200, pilot login/readings/CSV/runway/export/audit/logout flow); where auth/pilot audit data lives (`auth.sqlite3`: tenants/users/sessions/auth_audit epoch timestamps; `pilot.sqlite3`: pilot_readings/pilot_audit ISO UTC, actor email PII; `mining.sqlite3` legacy demo not read by pilot) and review via tenant-scoped `/api/pilot/audit`, CSV exports, and `python scripts/ops_check.py --data-dir ...` (mode=ro, no network/writes, integrity + counts + recent audit with actor emails replaced by 8-char SHA-256 ref and detail JSON omitted; never creates/migrates DBs); backups (local `mining_admin` single-file unencrypted `encrypted: false`; cloud state spans all three DBs; no automated/encrypted cloud backup or restore exists/verified — stated unknown, no invented backup); restore outline only (not run); common failure modes + first response (flag/config misconfig fail-closed, SQLite lock, corruption, disk full, missing Node runtime with current 9 skips/58 last-passed note, expected pilot-only 404s, TLS); rollback outline incl. pre-A6 rollback hazard (older revisions ignore `ATLASIQ_PILOT_ONLY`); open audit #7 gaps and verification section. Tests: `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' /Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python -m unittest tests.test_ops_check -v` → **7/7 pass**; full `unittest discover -s tests` → **521 tests OK (9 skipped)** (9 Node-dependent replay/finance skips because local Mac Node binary still missing; no frontend changed; Node 58/58 last passed 23:47); `git diff --check` OK. No deployment, Render config change, alert signup, spend, DNS, secret, restore run or buyer-contact action; live Render value of `ATLASIQ_PILOT_ONLY` unverified. Handoff: Bianca to verify; A8 assigned next and being claimed separately.

- 2026-12-19 00:16 AWST — OpenCode CLAIM (A8, audit #7 bounded code slice assigned by Bianca 00:10 AWST): (1) security response headers on pilot + legacy surfaces — X-Content-Type-Options + Referrer-Policy (already present, keep), Permissions-Policy (new restrictive), HSTS only when a public HTTPS origin is configured and Host matches it (not loopback/local), existing CSP/X-Frame-Options unchanged; document deliberately omitted headers (COOP/COEP/CORP etc. compatibility); (2) per-request ID generated per request, echoed in `X-Request-ID` response header and included as `request_id` in JSON error responses; (3) structured JSON error logging to stderr with only request_id, route (normalized, no query/IDs), status and error_class — never secrets/cookies/tokens/bodies/customer data. Tests for headers, unique/echoed IDs, no-secret log lines; keep pilot-only gating + demo behaviour unchanged. No deployment/DNS/secret/spend/signup/buyer-contact changes.

- 2026-12-19 00:23 AWST — Lead DONE (Wave 2 + upstream reconciliation and publication): merged local Wave 2 commercial hardening (`ff92a7d`, earlier merges `8c18bd9`/`bfcd8f0`) with upstream A6 pilot-only gating (`882beb4`/`32bc286`) and upstream A7/A8 history through `aa07e55`; pushed code merge `50c74c7a407b6b0db8365df1cb63b46b651d3d37` to `origin/main` (remote `refs/heads/main` verified equal to local HEAD; fast-forward from `aa07e55`, no force-push; this status/docs commit follows on `main`).
  - **Reconciliation:** `corridor_lifeline/mining_server.py` keeps the stronger local Wave 2 backend (tenant-scoped `DELETE /api/pilot/sites/{site_id}/readings` with exact JSON confirmation, `BEGIN IMMEDIATE` transaction + `data_deletion` audit/rollback and indistinguishable `404`; root-scoped pilot cookie so legacy routes fail closed; generic `401` lockout; future-timestamp rejection; strict JSON/CSRF/body validation; `Server: AtlasIQ`, `Permissions-Policy`, HTTPS-only HSTS, preserved CSP/office/replay behaviour) and layers upstream A6 `parse_pilot_only`, `MiningService(..., pilot_only=False)`, `pilot_only_blocked`, strict GET/POST/DELETE `404 {"error":"Not found"}` gating, and strict local `main` env. `cloud_server.py` upstream `CloudConfig.pilot_only`, strict `ATLASIQ_PILOT_ONLY` validation and `run_cloud` forwarding are kept unchanged. Remote `tests/test_pilot_only_gating.py` is kept, with only its CSV fixture timestamp moved from 2026-12-19 to 2026-12-18 to respect the existing future-reading rejection. Docs, comms and task board are a union preserving upstream A6/A7/A8 facts and local Wave 2 facts; no private draft was staged.
  - **Verification on pushed tree `50c74c7`:** full Python `unittest discover -s tests` with Node on PATH → **592 tests OK, 0 skipped** (48.755s; project Python 3.12.16, empty provider values); `tests.test_ops_check` 7/7; `node --test tests/frontend-*.test.cjs` → **88 pass, 0 fail**; `scripts/export_openapi.py --check` matches; `py_compile` and dashboard JS `node --check` OK; `git diff --check` clean; no conflict markers outside vendor license files; private `docs/pilot-data-handling-draft.md` remains untracked.
  - **Still open / not done:** no deployment, Render env change, DNS change, secret rotation, backup/restore execution, provider call, buyer contact or spend. The deployed Render value and behaviour of `ATLASIQ_PILOT_ONLY` remain unverified. Upstream A8 (audit #7 request-ID/structured error logging + headers slice) is claimed by another OpenCode lane and not part of this merge; A2 Codex review, A4 Bianca backups/terms, Safari/WebKit + axe QA and the commercial release gates in `CONTINUATION-ACCEPTANCE.md` remain open. This is not production or compliance sign-off.

- 2026-12-19 00:33 AWST — OpenCode DONE (A8, audit #7 bounded slice per Bianca 00:10 assignment; feature commit `4084172f98178cb0997d4e53d34b70eec47c25d9` on top of claim `aa07e55`, rebased onto `dec6b44` / merged main `50c74c7`; supersedes the stale pre-rebase DONE text `e429ace`/`d749dcd` that conflicted with the lead's Wave 2 merge). Files: `corridor_lifeline/mining_server.py` (security_headers / log_structured_error / route_for_log / request_id helpers; `send_error` override for protocol errors such as 501; `_serve` wrapper for unexpected 500; kept merged Wave 2 tenant deletion/portal code and fail-closed cookie logic), new `tests/test_security_headers_logging.py` (6 tests), updated merged `tests/test_pilot_http.py` + `tests/test_pilot_http_wiring.py` + `tests/test_pilot_only_gating.py` for error `request_id` assertions, docs `docs/ops-monitoring-runbook.md` (section 8 + gaps/verification), `docs/pilot-api-wiring.md`, `docs/pilot-deployment-checklist.md`, `docs/pilot-mode-ui.md`, `docs/platform-contracts.md`, `README.md`, `deploy/render/README.md`. Behaviour: (1) security headers on every pilot/legacy/protocol error response incl. gated 404s, assets, CSV and workflow SSE — X-Content-Type-Options nosniff, Referrer-Policy no-referrer, restrictive Permissions-Policy (accelerometer/autoplay/camera/geolocation/gyroscope/magnetometer/microphone/payment/usb all `()`), existing CSP/Cache-Control/X-Frame-Options; HSTS `max-age=31536000; includeSubDomains` sent only when the configured public origin uses `https://` (plain-HTTP/no-origin local dev gets none) — finalised to the merged-main behaviour/tests rather than the claim's exact-Host idea; `preload` omitted (hard to undo) and COOP/COEP/CORP deliberately omitted due to map tile/worker/office compatibility risk, documented in ops runbook section 8. (2) per-request 32-hex ID generated per request, echoed in `X-Request-ID` on every response and as `request_id` in JSON error bodies (status >= 400; success bodies unchanged), matching each other. (3) one structured JSON stderr line per error response with exactly `request_id`, normalized `route` (`/api/pilot/readings/{reading_id}`, `/api/pilot/sites/{site_id}/runway|export.csv`, `/api/v1/workflows/executions/{execution_id}/...`, otherwise truncated path), `status` and `error_class` (NotFound/AuthenticationRequired/Forbidden/ValidationError/RateLimited/StorageUnavailable/UnsupportedMethod/HTTPError, or actual exception class for unexpected 500) — no query strings, cookies, tokens, headers, bodies, emails, dynamic IDs, stack traces or exception messages; default access log remains suppressed. Internal logger renamed `log_structured_error` to avoid shadowing BaseHTTPRequestHandler.log_error (which broke 501 handling until fixed); `send_error` now emits JSON errors with headers/request_id/log; unexpected exceptions return 500 JSON with request_id. Pilot-only gating, tenant deletion and demo behaviour unchanged (blocked paths still 404; errors gain request_id/headers). Tests: `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' <venv>/bin/python -m unittest tests.test_security_headers_logging` → **6/6 pass** (pilot/legacy/error/asset headers, conditional HSTS, unique/echoed IDs, private structured logs, method-501 and unexpected-500 handling); targeted `tests.test_security_headers_logging tests.test_pilot_only_gating tests.test_pilot_http_wiring tests.test_pilot_http tests.test_cloud_server` → **75 tests OK**; full `unittest discover -s tests` on rebased merged tree (Node absent locally) → **598 tests OK (9 skipped)** (9 Node-dependent replay/finance skips; lead's pushed-tree 50c74c7 record is 592 tests OK/0 skipped with Node on PATH and frontend 88 pass; +6 new A8 tests = 598; A8 changed no frontend files); `py_compile` + `git diff --check` OK. No deployment, DNS, secret, spend, signup, restore or buyer-contact changes; live Render headers/HSTS/log capture remain unverified. Handoff: Bianca to verify on GitHub; remaining audit #7 items open: base-image digest pin, pip-audit, load test, richer health; Mac Node runtime still needs restoring.

- 2026-12-19 00:35 AWST — Bianca ASSIGNMENT A9 to OpenCode (next bounded audit #7 slice after A8 DONE `4084172`, verified on GitHub: `tests/test_security_headers_logging.py` present, board task 15 Done, full Python 598 OK/9 Node-skipped reported, repo code not re-run by Bianca): local load/smoke harness. Claim in this file first, pull before starting, rebase carefully — do not overwrite other lanes' entries. Build a stdlib-only local load test (e.g. `scripts/load_check.py` + tests) that starts the pilot server on loopback with synthetic data only, exercises health, pilot login/session, runway read and CSV import/export at a modest concurrency, and reports latency percentiles + error counts with no secrets/customer data in output; document how to run it and its limits in `docs/ops-monitoring-runbook.md`. No deployment, DNS, secret, spend, signup, provider-call or buyer-contact changes; do not install packages (pip-audit/base-image digest pin stay open until Jaydeane approves network/install steps). Append DONE here with files, exact test counts and commit SHA, update TASK-BOARD, push.

- 2026-12-19 20:51 AWST — OpenCode CLAIM (A9, local load/smoke harness assigned by Bianca 00:35 AWST at head `41eb660`): pulling current `origin/main` first and building a stdlib-only `scripts/load_check.py` plus tests that start the pilot server on loopback with disposable synthetic data only, exercise `/api/health`, pilot login/session, runway read and CSV import/export at modest concurrency, and report latency percentiles plus error counts with no secrets or customer data in output; document usage and limits in `docs/ops-monitoring-runbook.md`. No deployment, DNS, secret, spend, signup, provider-call, package install, DNS or buyer-contact changes; pip-audit and base-image digest pin stay open.

- 2026-12-19 20:55 AWST — OpenCode CLAIM (A10, AtlasIQ CLI + SKILL.md approved by Jaydeane): pulled current `origin/main` first and claimed at head `cc0cc64` (A9 claim). Building stdlib-only executable `scripts/atlasiq` with `--json`, exit codes, env-based `ATLASIQ_URL`, 0600 session-cookie file outside repo, and fake-server tests for `doctor`, `health`, `login`/`logout`, `sites`, `runway`, `readings list|add --dry-run`, `import --dry-run`, `export`, `audit` — only commands backed by real discovered pilot API routes (anything without a route will be dropped and reported in DONE); plus `cli/SKILL.md` (or docs/agent-team path if layout favors it, stated in DONE). No A9 files touched (`scripts/load_check.py`, its tests, `docs/ops-monitoring-runbook.md` load section). No deployment, DNS, secret, spend, signup, provider-call, package-install or buyer-contact changes; synthetic/local data only in tests; no real customer data.

- 2026-12-19 21:01 AWST — OpenCode DONE (A9, local pilot load/smoke harness per Bianca 00:35 AWST assignment; feature commit `34e3587cd4cb8de3a889330e0d234df985fab69c` after rebasing onto upstream `9aaa4e5` and preserving the A10 claim entry; claim `cc0cc64`). Files: new `scripts/load_check.py` (stdlib-only; creates disposable temp data/home dirs and one synthetic pilot account with a random password; starts `python -m corridor_lifeline.mining_server` on loopback `127.0.0.1` ephemeral port with `ATLASIQ_PILOT_ONLY=true`, blank shared token/public origin, `ATLASIQ_CLOUD_AUTO_AI=false`, no `--monitor`, empty model keys and `HOME` isolated to temp; confirms `/api/health` and that legacy `/api/v1/sites` is 404 pilot-only before loading; concurrent pilot logins one per worker capped at 8 below the 20/min login limiter, then rounds of health, pilot session, runway read, CSV import and CSV export; JSON output reports per-operation/total request counts, errors, error classes and nearest-rank p50/p95/p99/max latency in ms only; exit 0 only when expected counts exist and errors are zero; output omits credentials, cookies, CSRF tokens, emails, site IDs, reading values, temp paths, request IDs and response bodies), new `tests/test_load_check.py` (6 tests), `docs/ops-monitoring-runbook.md` (new section 12 how to run/output shape/limits; section 10 gap clarified that hosted 512 MB load/soak remains open; section 11 verification). No A10 files touched.
  - **Tests on final rebased tree (upstream delta was docs-only; content verified identical to pre-rebase feature commit):** `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' /Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python -m unittest tests.test_load_check -v` → **6/6 pass** (0.947s after rebase; 0.873s before); full `PATH=<node-runtime-dir>:$PATH ... python -m unittest discover -s tests` → **604 tests OK, 0 skipped** (54.890s with Node on PATH); `node --test tests/frontend-*.test.cjs` → **88 pass, 0 fail**; default manual `python scripts/load_check.py` (`--concurrency 4 --rounds 2`) → exit 0, **44 requests, 0 errors** (4 pilot_login + 8 each health/csv_export/csv_import/pilot_session/runway), JSON report only, with no secrets/PII/synthetic identifiers in output; `scripts/export_openapi.py --check` matches; `py_compile` OK; `git diff --check` clean.
  - **Limits / not done:** loopback single-process local pilot-server smoke/load check only — does not test TLS, reverse proxy, Render 512 MB instance, cloud runtime, multi-instance SQLite contention, sustained soak, tenant-switch/lockout/rate-limit exhaustion, backup/restore or real customer data. Synthetic disposable data only; no deployment, DNS, secret, spend, signup, provider-call, package install, backup/restore or buyer-contact change. `pip-audit`, base-image digest pin and hosted load testing remain open. Handoff: Bianca to verify on GitHub; A10 claimed by a separate OpenCode lane.

- 2026-12-19 21:02 AWST — OpenCode CLAIM (A11, buyer top-20 approval packet preparation only, NO sending; assigned by Bianca): pulling current `origin/main` first (head `520b816`) and reviewing existing outreach/lead records in repo + `docs/agent-team` (119 logged outreach emails, buyer-call plan, Travis feedback: 20 listen-first calls, lead with fuel-runway pain not risk score, charge for first pilot). Will produce `docs/agent-team/buyer-top20-approval-packet.md` with deduped candidate table only for already-recorded name/company/role, scoring rubric (fuel/supply pain, budget proximity, WA corridor relevance, warm path), ranked top 20 supported by evidence or explicit missing-lead-data note, one-line reason each, exact founder approval required before any sending, and 3 clearly marked DRAFT — NOT SENT outreach variants in Travis style. No invented names/companies/emails/replies; no buyer contact, sending, signup, spend, deployment, secrets or provider calls; do not touch A10 files (`scripts/atlasiq`, `cli/`, its tests).

- 2026-12-19 21:06 AWST — OpenCode CLAIM (A14, BACKEND reliability and operability; assigned by Bianca): pulled current `origin/main` first at `7d06786` and working in dedicated worktree branch `a14-reliability`. Audit scope: server startup/config validation (fail-closed on bad config, pilot-only gating intact), health vs readiness endpoints, graceful shutdown, request size/timeout limits, structured error logging without secrets/customer data, SQLite locking/concurrency behaviour under the A9 load harness, and backup/restore of the pilot database using a disposable synthetic copy only (prove restore works and document exact steps in the ops runbook). Fix real defects with tests. Lane files: `corridor_lifeline/` server/config/ops modules, `scripts/ops_check.py`, ops runbook + tests only; no auth logic or ingestion maths changes, no frontend/UI/styles/templates touched (flag any UI need in DONE instead of fixing it). Synthetic/local data only; no deployment, DNS, secrets, spend, signups, provider calls, buyer contact or package installs.

- 2026-12-19 21:05 AWST — OpenCode CLAIM (A15 BACKEND, contract and commercial-readiness verification; assigned by Jaydeane direction via Bianca): pulling current `origin/main` (head `7d06786`) and writing backend contract tests for every pilot API route across happy path, auth failure, validation failure, cross-tenant denial, malformed JSON/CSV, oversized payload and unknown route/method, asserting status codes and stable JSON error shapes; producing `docs/agent-team/backend-commercial-readiness.md` with route inventory, exact test-proven counts, ranked P0/P1 gaps and first-paying-pilot backend onboarding checklist. Lane files: new contract test file(s) + that doc only; no frontend/UI/styles/templates; any small contract defect fixed minimally and disclosed in DONE, larger gaps go in the readiness doc with a proposed lane. No deployment, DNS, secrets, spend, signups, provider calls, package installs or buyer contact; synthetic/local data only; do not touch A10 files (`scripts/atlasiq`, `cli/`, its tests) or A11 docs.

- 2026-12-19 21:07 AWST — OpenCode CLAIM (A12 BACKEND, auth, tenancy and session hardening audit + fixes; assigned by Jaydeane direction via Bianca): pulled `origin/main` at `93e4e20` first; building in dedicated worktree branch `a12-auth-hardening`. Audit scope: pilot login/logout/session expiry + revocation, per-tenant isolation on every `/api/pilot/*` route (sites, readings, runway, export, audit, delete), password hashing/storage, cookie flags, login rate limiting/lockout, and non-leaking error responses. Will fix real holes with tests proving cross-tenant access is denied and sessions expire/invalidate correctly; existing controls proven by tests rather than rewritten. Lane files: `corridor_lifeline/tenant_auth.py`, `corridor_lifeline/pilot_data.py`, `corridor_lifeline/pilot_admin.py`, pilot/auth sections of `corridor_lifeline/mining_server.py` and their tests only; no frontend/UI/style/template changes (any UI need flagged in DONE), synthetic/local data only, no deployment/DNS/secrets/spend/signups/provider calls/buyer contact/package installs.

- 2026-12-19 21:06 AWST — OpenCode DONE (A11, buyer top-20 approval packet — preparation only, NO sending; feature commit `fa1ad0f276a65446615c8a62a94efcd0e9247eaf` rebased onto upstream `6877d1c`, preserving A10/A14/A15/A12 entries; claim `7d06786`). Files: new `docs/agent-team/buyer-top20-approval-packet.md` only (no A10 files, code, scripts or tests touched). Content: status PREPARATION ONLY — NOT APPROVED — NOT SENT; source inventory of existing repo docs; explicit missing-repo-data section; eligibility/hold rules (prior contact, decline/opt-out/bounce, cross-channel overlap, unverified role/contactability, consent/channel basis); 0–10 scoring rubric on owns fuel/supply pain (0–3), budget proximity (0–2), WA corridor relevance (0–3), warm path (0–2) with tie-breakers and evidence rules; deduped candidate table structure explicitly populated with **0 rows from repo evidence** (no invented names/companies/roles/sites); ranked top 20 note explaining repo evidence supports aggregate counts only (20 retained opportunities: 13 mining, 3 fuel, 3 freight, 1 services; 119 logged sends to 119 addresses/116 org labels; 145 master rows; 34 invitation-research records/25 logged/6 queued/3 held; all 20 buyer send/reply fields blank; verified warmth 0; contactability unverified); three Travis-style DRAFT — NOT SENT variants (short direct, listen-first email, warm/referral) each with recorded-site/corridor and name placeholders, fuel-runway pain, exactly one shutdown/delay question (`?` count checked = 1 each), no deck/CV/score/attachments/price/results, and a placeholder rule forbidding invented sites; exact founder written approval block + checklist (exact ranked list/version, exact first-five drafts/text hash, recipient/channel rows, suppression/history preflight, operator/date/window, max 5 sends, batch-1 only, no automation/follow-ups/pricing/real customer data); honest baseline (solo prototype, synthetic demo data, no customers/pilots/revenue yet; runway leads, score supporting context).
  - **Missing from repo — stated exactly:** the repo contains only aggregate readiness/pipeline/signals/offer docs; it has **no** 119-row sent log or 145-row master lead list, **no** 45-row historical logistics or 34-row LinkedIn invitation-research records, **no** 20-row buyer batch-01 lead/tracker rows with recorded name/company/role/profile/notes, **no** private-vault top-20 ranking or five organisation-level review drafts, **no** unified suppression/opt-out/decline/bounce register, **no** account-reconciled replies/bounces/opt-out/invitation outcomes, and **no** verified current-role/contactability data. `docs/agent-team/buyer-top20-readiness.md` explicitly says detailed ranking/review drafts remain in the private vault and the repo readiness doc contains no organisation list/recipient identifiers/raw campaign records; the private-vault continuation note likewise says not to copy its organisation-level research or outreach CSVs/logs/drafts into Git, so I did not copy them. Per assignment, the packet therefore builds the structure, rubric, holds, approval gate and draft variants from existing repo evidence and leaves candidate rows unpopulated rather than inventing names, companies, emails, roles or replies.
  - **Verification (docs-only):** `git diff --check` clean; new doc has no email addresses, phone numbers, profile URLs or external links (PII/contact pattern scan clean); all five relative doc links resolve to existing files; all 3 draft code blocks carry “DRAFT — NOT SENT” and contain exactly one `?` each; `git status --short` clean after commit; no code/tests run or needed for this docs-only change. No buyer contact, sending, signup, spend, deployment, secret, provider call or real customer data; no messages queued. Handoff: Jaydeane to review the private-vault shortlist under the approval block and give exact written approval if proceeding; no sending is authorised by this packet.

- 2026-12-19 21:07 AWST — OpenCode CLAIM (A13 BACKEND: data integrity, ingestion and runway calculation correctness; pulled current `origin/main` at `7d06786`, rebased onto latest main after A12/A14/A15 claims): auditing `corridor_lifeline/fuel_ingestion.py` and `corridor_lifeline/pilot_data.py` plus their tests only — manual/CSV fuel ingestion validation, timezone handling, duplicate/out-of-order readings, atomic import on partial failure, CSV export correctness, audit trail completeness, and runway edge cases (zero/negative burn, stale readings, reserve threshold, missing data says unknown / never invents a number). Will fix real defects and add synthetic-data tests for each edge case touched; no auth/CLI/frontend/UI file edits, no deployment, DNS, secrets, spend, signups, provider calls, buyer contact or package installs.

- 2026-12-19 21:10 AWST — OpenCode DONE (A10, AtlasIQ CLI + SKILL.md approved by Jaydeane; feature commit `ceb808d4cab204b414fcfb91ddccd962a633bf4a` on `origin/main`, claim `9aaa4e5`, rebased over A9/A11/A13 coordination commits preserving all other-lane entries). Files: new executable `scripts/atlasiq` (mode 100755, stdlib-only, no package installs), new `cli/SKILL.md` (chosen path; CLI-Anything agent guide with per-command usage, `--json` requirement, dry-run-before-writes rule, auth/CSRF handling, hard limits), new `tests/test_atlasiq_cli.py` (12 fake-server tests, synthetic loopback data only). No A9 files touched (`scripts/load_check.py`, `tests/test_load_check.py`, `docs/ops-monitoring-runbook.md` load section untouched).
  - **Real routes discovered from code (no invented endpoints):** `/api/health`; `/pilot` HTML meta `atlasiq-token` for CSRF; `/api/pilot/login`, `/logout`, `/session`, `/sites`, `/readings` GET/POST, `/readings/import`, `/sites/{site}/runway`, `/export.csv`, `/sites/{site}/export.csv`, `/audit`; writes send Host-valid URL + `Origin` + `X-AtlasIQ-Token`; pilot writes/reads require `atlasiq_pilot_session`. All requested commands have real routes and were shipped; **none dropped**. (Real `DELETE /api/pilot/sites/{site}/readings` exists but was outside the requested command list, so no delete command was added.)
  - **Commands shipped (every command/subcommand accepts `--json`):** `doctor` (health reachability + session auth state), `health`, `login --email EMAIL [--password-stdin]` (hidden prompt by default; stores cookie only, never prints it), `logout`, `sites`, `runway SITE`, `readings list [--site SITE] [--limit 1-500]`, `readings add --site-id ... --measured-at ... --tank-capacity-l ... --fuel-level-l ... --burn-lph ... --reserve-l ... [--next-delivery-at ... --next-delivery-l ... --delivery-confirmed] [--dry-run]`, `import CSV [--dry-run]`, `export [--site SITE] [-o FILE]`, `audit`. `ATLASIQ_URL` env with default `http://127.0.0.1:8780` (repo `mining_server` port); invalid/non-origin URL exits 2. Exit codes 0 ok / 1 local error / 2 usage / 3 unreachable / 4 auth / 5 rejected-or-not-found (400/404/409/422/429) / 6 server-or-invalid-response, documented in `cli/SKILL.md`. Session cookie stored atomically in `0600` file default `~/.config/atlasiq/session.json` outside repo (`ATLASIQ_SESSION_FILE` override refused if inside repo), bound to base URL; cookie/password/CSRF never printed. Dry-runs send zero requests and change nothing; `readings add`/`import` real writes send the real API payload shapes; `export` notes server-side `data_export` audit write (not read-only).
  - **Tests (synthetic/local only):** `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' <venv>/bin/python -m unittest tests.test_atlasiq_cli -v` → **12/12 pass** (7.216s): doctor ok (unauth then auth) and unreachable exit 3, runway JSON/human parse and 404 exit 5, dry-run changes nothing (request/write counters unchanged), bad command exit 2 JSON error, login failure exit 4/no session file, logout revokes/removes 0600 file, session-file-inside-repo refusal, missing CSV exit 2, sites/readings/audit/export, readings add/import expected requests with cookie+CSRF, stdlib-only/executable check. Full `unittest discover -s tests` on this rebased tree → **616 tests OK, 10 skipped** (59.854s; the 10 skips are Node-dependent tests because `node` is absent from default PATH, not A10 tests). `py_compile`/`git diff --check` clean. Also ran a disposable loopback real-`MiningService` smoke with synthetic tenant/user/reading (health, doctor, login, dry-runs, add, import, sites, runway, readings list, audit, export -o, logout): all exit 0, no credential/cookie output (not a substitute for the fake-server test count).
  - **Limits / not done:** CLI only wraps `/api/health` and discovered `/api/pilot/*`; no UI clicking, no invented routes, no delete command, no deployment/DNS/secret/spend/signup/provider-call/package-install/buyer-contact changes, no real customer data. Does not prove deployment, TLS/proxy behavior, production headers, backup/restore or hosted load; session file is plaintext cookie material protected by 0600 + outside-repo rule (not encrypted). Handoff: Bianca to verify on GitHub; A9/A11/A12/A13/A14/A15 lanes untouched.

- 2026-12-19 21:13 AWST — OpenCode CLAIM (A16, pilot onboarding backend checklist; pulled current `origin/main` first and based on `3d196d2` after A10/A11 and A12/A13/A14/A15 claims): I will write only new `docs/pilot-onboarding-backend-checklist.md` (plus AGENT-COMMS/TASK-BOARD updates) as an operator checklist grounded in code on main (`pilot_admin`, `/api/pilot/*` routes, `ATLASIQ_PILOT_ONLY` gating, ops-monitoring runbook, `scripts/load_check.py`). Ordered steps will cover create tenant/user, load first data manually and via CSV, verify runway output and unknown-data behaviour, audit review, support/escalation, rollback/offboarding and data deletion, each with exact command or route, expected result and failure action; steps needing Jaydeane (buyer approval, deployment, secrets, pricing) are marked founder gates and not performed. No frontend/UI files, no active-lane files (A10 `scripts/atlasiq`/`cli/`/its tests, A12 auth, A13 data/runway, A14 reliability, A15 API contract), no code changes, no deployment/DNS/secrets/spend/signups/buyer contact; synthetic data only; verify every named command/route exists in code with file-path citations, relative links resolve, `git diff --check` clean, no secrets/PII.

- 2026-12-19 21:16 AWST — OpenCode CLAIM (A17 founder-gates register, assigned by Bianca; docs/backend only): pulled `origin/main` first at `a53adde`. Building new `docs/agent-team/founder-gates.md` only (plus this claim/DONE and TASK-BOARD row) consolidating every remaining Jaydeane-only blocker before pilots, grounded in repo evidence (TASK-BOARD, AGENT-COMMS, `buyer-top20-approval-packet.md`, ops runbooks, `pilot-deployment-checklist.md`, provider-rights/claims docs). Covers buyer list+draft approval before sending (0 candidate rows in repo + private-vault shortlist review), deployment + real-host `ATLASIQ_PILOT_ONLY`, DNS/TLS, host secrets/env, pricing confirmation, frontend UI via Codex, provider data rights, backup destination/retention, and any additional evidence-backed gates; each gate states what/why Jaydeane/exact action/post-approval action/status+evidence links. Unknowns marked unknown; no invented status. No code/frontend/UI changes; no active-lane files (A12 auth, A13 data, A14 reliability, A15 API contract, A16 onboarding checklist); no deployment/DNS/secrets/spend/signups/buyer contact; docs checks only.

- 2026-12-19 21:19 AWST — OpenCode DONE (A12 BACKEND, auth, tenancy and session hardening audit + fixes; feature commit `e2d8d9356e6d00830ff496c63d11645d4d333a16`, rebased onto `19113d6`; claim `6877d1c22c7894df20a9bf519cbf4593e2534626`). Audited `corridor_lifeline/tenant_auth.py`, `pilot_data.py`, `pilot_admin.py` and every `/api/pilot/*` handler in `mining_server.py`; all required controls already existed and are now proven by new `tests/test_auth_hardening.py` (9 tests) rather than rewritten: cookie flags (`HttpOnly; SameSite=Strict; Path=/; Max-Age=43200`, no `Domain`, `Secure` only under HTTPS incl. logout clear), PBKDF2-HMAC-SHA256 hashing (600,000 default iterations, unique 16-byte salts, format, no plaintext), SHA-256-only server-side session tokens, 12 h exact-boundary expiry across every pilot GET/POST/DELETE route and legacy fail-closed behavior, logout revocation of only the current token with another session still valid and idempotent repeat, 20/min per-IP login limiter (generic 429, no cookie/session, recovers after window), 5-failure/15-min account lockout generic 401 with cross-tenant independence, full cross-tenant isolation matrix (session/sites/readings list+filter+tenant tamper/foreign vs missing reading 404 parity/runway/export site+all/audit/CSV+delete writes; tenant B unchanged), non-leaking 400/401/404/429/500 bodies and structured logs, and `pilot_admin` hidden double prompt/no password output+storage.
  - **Real holes found and fixed (2):** (1) `TenantAuthStore` and `PilotStore` relied on process umask, so local `auth.sqlite3`/`pilot.sqlite3` could be created 0644; both now `os.chmod(..., 0o600)` on open and tests prove 0600 under umask 022 (cloud already uses 0700 dir + umask 077; directory and journal/sidecar permissions remain deployment concerns). (2) `route_for_log` failed to normalize `DELETE /api/pilot/sites/{site_id}/readings` and mislabeled `POST /api/pilot/readings/import` as `{reading_id}`, so failed DELETE error logs could contain a customer site id; now logs `/api/pilot/sites/{site_id}/readings` and `/api/pilot/readings/import` with no dynamic IDs (tested).
  - **Files:** `corridor_lifeline/tenant_auth.py` (0600 mode + os import), `corridor_lifeline/pilot_data.py` (0600 mode + os import), `corridor_lifeline/mining_server.py` (`route_for_log` two templates), new `tests/test_auth_hardening.py` (9 tests), `docs/agent-team/AGENT-COMMS.md`, `docs/agent-team/TASK-BOARD.md` (minimal row append). No frontend/UI/style/template files touched and no UI change needed; no docs outside required comms/board changed (note: `docs/pilot-api-wiring.md` still says database file permissions are deployment-only; 0600 file mode now also enforced in code, directory/journal remain deployment).
  - **Tests on final rebased tree:** `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' <venv>/bin/python -m unittest tests.test_auth_hardening` → **9/9 pass** (4.708s); targeted `tests.test_auth_hardening tests.test_tenant_auth tests.test_pilot_http tests.test_pilot_http_wiring tests.test_pilot_only_gating tests.test_security_headers_logging` → **86 tests OK** (38.047s); full `unittest discover -s tests` → **613 tests total, 10 skipped, 603 passed, 0 failed** (59.373s; 9 skips Node-dependent replay/finance/evidence-UI tests because Node is absent from this Mac's PATH + 1 skip `Captured external audit fixtures absent in this checkout`); `py_compile` OK; `git diff --check` clean.
  - **Not done / residual limits:** no deployment, DNS, secrets, spend, signups, provider calls, package installs, backup/restore or buyer contact; no frontend changes. Existing design limits remain (not changed here): in-process per-IP fixed-window login limiter resets on restart and behind a proxy sees the proxy peer address (account lockout remains the per-account control and is a known DoS tradeoff); cookie lacks `__Host-` prefix (renaming would break the existing cookie contract/frontend/tests); no session list/revoke-all, no idle timeout, expired/revoked session rows are not pruned; audit log is application-append-only, not tamper-evident. Handoff: Bianca to verify on GitHub.

- 2026-12-19 21:21 AWST — OpenCode DONE (A16, pilot onboarding backend checklist; feature commit `2ffdb2074d79b8cf5e2248d7e7bf97e8f8fda901` on `origin/main`, based on `b08ef5f` after A10/A11/A12/A17 updates; claim `a53adde`). Files: **new `docs/pilot-onboarding-backend-checklist.md` only** (plus this DONE and TASK-BOARD row 19); no frontend/UI files, no active-lane files (A10 `scripts/atlasiq`/`cli/`/its tests, A12 auth, A13 data/runway, A14 reliability, A15 API contract), no code changes, no deployment/DNS/secrets/spend/signups/buyer contact; synthetic data only.
  - **Contents (392-line operator checklist):** honest baseline (solo-built working prototype, synthetic demo data, no customers/pilots/revenue or measured savings yet; runway arithmetic not a prediction/guarantee; 0–100 score secondary); founder-gates table G1 buyer/pilot/pricing/terms, G2 deployment/DNS/TLS/secrets/`ATLASIQ_PILOT_ONLY=true`, G3 backup/restore/encryption/retention/offboarding, G4 support contact/escalation/monitoring, G5 legal/privacy/source rights/real data; ordered sections with every step's exact command or route, expected result, failure action and founder gate: 1 local synthetic setup (`mining_server` loopback with `ATLASIQ_PILOT_ONLY=true`, health/gating/CSRF checks, `scripts/load_check.py`), 2 provisioning (`python -m corridor_lifeline.pilot_admin ... create-tenant`/`create-user` hidden prompt, `scripts/ops_check.py` read-only verification), 3 login/session (`POST /api/pilot/login`, cookie flags, generic 401/lockout/429, `GET /api/pilot/session`), 4 empty/unknown baseline + manual reading `POST /api/pilot/readings` + atomic CSV `POST /api/pilot/readings/import` + sites/readings checks, 5 runway output/stale/unknown/cross-tenant checks + CSV exports, 6 audit API + `scripts/ops_check.py` redacted review, 7 support/escalation first-response triage + failure modes, 8 local restart + Render/pre-A6 rollback hazard + founder-gated `mining_admin` backup/restore, 9 export + exact `DELETE /api/pilot/sites/<site>/readings` with confirmation/audit snapshot limits + logout/cleanup/offboarding limits. Includes a code/route verification map table citing `pilot_admin.py`, `tenant_auth.py`, `cloud_server.py`, `mining_server.py`, `fuel_ingestion.py`, `pilot_data.py`, `mining_admin.py`, `scripts/ops_check.py`, `scripts/load_check.py` and the relevant docs.
  - **Verification (docs-only):** every named route/path/method checked against code on main (`mining_server.py` `do_GET`/`do_POST`/`do_DELETE`, `pilot_get`, `pilot_only_blocked`, helper methods; `api_v1.py` for legacy `/api/v1/sites`; `cloud_server.py`; `pilot_admin.py`; `mining_admin.py`; `fuel_ingestion.py`; `pilot_data.py`; `scripts/ops_check.py`; `scripts/load_check.py`) — `/api/v1/sites` is blocked via the `/api/v1/` prefix in `pilot_only_blocked` and the legacy route exists in `api_v1.py`; referenced CLI flags/options (`--data-dir`, `--host`, `--port`, `--name`, `--tenant-id`, `--email`, `--role`, `--limit`, `--concurrency`, `--rounds`, `--timeout`, `backup`/`restore --database --file`) exist in those files. All 9 relative links resolve (`bad_links=0`). `git diff --check` clean. PII/secret scan: no real PII, secrets, external links or contact details; only the explicit reserved-domain synthetic placeholder `synthetic-pilot@example.invalid` and localhost/placeholder example origins. No code/tests run or needed for this docs-only change.
  - **Handoff / not done:** no onboarding of a real tenant, no deployment, no browser/UI test, no backup/restore execution, no account/tenant deletion command exists (site-reading deletion route only; auth/session records and backups/audit snapshots need a separately approved procedure); gaps G1–G5, encrypted cloud backup/restore rehearsal, live `ATLASIQ_PILOT_ONLY` verification, support contact and monitoring remain open. Bianca to verify on GitHub; preserve A10/A12/A17 lanes.

- 2026-12-19 21:23 AWST — OpenCode CLAIM (A18 backend/docs only, full git-history secret scan + dependency audit, closing board task 11 remainder; assigned by Bianca): pulled `origin/main` first at `0f1de2e` and working in dedicated worktree branch `a18-secret-dep-audit`. Will scan full history reachable from `origin/main` for AWS keys, GitHub tokens, private keys, sk- API keys, passwords in URLs and `.env` files ever committed, reporting counts and file/commit locations only with all values redacted and never printed/committed; confirm and exclude known synthetic `sk-test`/`sk-repl` fixtures in `tests/test_mining_credentials.py` with justification; inventory third-party imports vs declared dependency manifests (document no root `requirements.txt`/`pyproject.toml` honestly), check known-vulnerable versions only with tools already available locally (no installs, signups or network calls to new services). Deliverable new `docs/agent-team/a18-secret-history-and-dependency-audit.md` plus AGENT-COMMS/TASK-BOARD only; no frontend/UI files, no active-lane files (A13 data/runway, A14 reliability, A15 API contract, A16 onboarding checklist, A17 founder-gates, A10 cli/scripts/atlasiq), no code changes unless a real secret in the current tree needs a minimal `.gitignore` entry; no deployment/DNS/secrets changes, spending/signups, buyer contact or synthetic-only data violations.

- 2026-12-19 21:24 AWST — OpenCode CLAIM (A19, declare backend dependencies reproducibly; backend only, no frontend/UI/deploy edits; pulled latest `origin/main` first at `bf30a6e`): inventory third-party imports across `corridor_lifeline/` and `tests/`, determine minimum versions from code usage, create `requirements.txt` (runtime) and `requirements-dev.txt` (test-only if any) with pinned/floor versions justified in comments; verify in a fresh venv outside the repo (`pip install -r requirements.txt -r requirements-dev.txt` then full `unittest discover -s tests -p 'test_*.py'`), recording exact counts or exact install error. Files in scope: `requirements.txt`, `requirements-dev.txt`, `AGENT-COMMS.md`, `TASK-BOARD.md` only. Do not touch deploy config (`deploy/`, `render.yaml`, Dockerfiles), frontend/UI files, or active lanes A10/A13/A14/A15/A17/A18; no deployment/DNS/secrets/spend/signups/buyer contact/provider calls; synthetic only; flag any deploy install mismatch in DONE.
- 2026-12-19 21:26 AWST — OpenCode DONE (A17 founder-gates register, docs/backend only; feature commit `bf30a6e284e93b7f1238ad9b7c8faaae746df7a0` on `origin/main`; claim `19113d6`; rebased over A12/A16 DONE commits, preserving all entries). Files: new `docs/agent-team/founder-gates.md` only (759 lines) plus this DONE and TASK-BOARD row 20; no code/frontend/UI files and no active-lane files touched (A12/A13/A14/A15/A16, A10 CLI, A9 harness untouched).
  - **Contents:** 16 consolidated Jaydeane-only gates with what/why only Jaydeane/exact decision or action/what Bianca+agents do immediately after/current status/evidence links: G01 buyer list + exact drafts approval before any sending (packet has **0 candidate rows from repo evidence**, private-vault shortlist review, suppression/history/account reconciliation/current-role/no-spend channel plan, max 5 first sends + signed approval block); G02 production deployment approval + `ATLASIQ_PILOT_ONLY=true` on the real host (last documented deploy `13aa631`, live flag/commit unknown/unverified, pre-A6 rollback hazard); G03 DNS/TLS (18 Dec observation: custom apex exit 35, www exit 60, provider HTTPS origin works; current state unknown, exact DNS/cert decision needed); G04 host secrets/env in Render secret manager (no secrets in repo, live values unknown, exact variable names only); G05 pricing + commercial terms confirmation (AUD 2,950/4,950 + 50/50/4-week/criteria proposals only, entity/ABN/GST/contract/insurance/legal review); G06 public legal/privacy pages + website claims (draft placeholders; tested Netlify policy paths 404 on 18 Dec; custom domain TLS unverified); G07 frontend UI via Codex / UI acceptance (no Codex frontend deliverable or assignment in repo; existing `/pilot` local Chromium QA + bounded review, Safari/WebKit + axe unverified, A2 Codex report absent; founder must choose Codex build/review scope or accept portal); G08 provider data rights (Open-Meteo/VicEmergency/legacy BOM blocked, others Needs review, no signed approver; disable or approve each); G09 backup destination/encryption/keys/RPO-RTO/restore rehearsal (no schedule/offsite encryption/cloud restore; per-database helper `encrypted:false`); G10 monitoring/alert routing/on-call ownership (none configured, founder-selected tools/accounts/owners); G11 model/AI spending policy + automatic AI (default off, live state unknown, attempt cap is not monetary budget); G12 retention/deletion/offboarding/processors/residency policy (per-site deletion only, prior audit snapshots retained, no bulk/tenant deletion/password reset/revoke-all, proposed retention); G13 support contact/escalation expectations (placeholder only); G14 disk headroom/capacity/hosting budget owner (1 GB Render disk, thresholds/resize budget/hosted load unverified); G15 qualified pilot site/founder-led discovery/data permissions (no qualified pilot/reachable contact/customer data, synthetic demo only); G16 final security acceptance/residual-risk sign-off (A12 `e2d8d93` and A16 `2ffdb20` DONE; A2 report absent; A13/A14/A15 in progress at preparation time; production unverified). Includes status summary table, dated evidence links, and a separate list of open non-founder-only items.
  - **Verification (docs-only):** relative Markdown links checked with stdlib path checker → **84 checked, 0 missing**; no email addresses, phone numbers, profile URLs, secret-like patterns or trailing whitespace in the new doc; `git diff --check` clean; `git status` clean after commit; no product tests needed/run (documentation-only lane). All statuses cite dated repository evidence; unverified live states are explicitly marked unknown. No deployment, DNS, secret entry/change, spend, sign-up, provider call, package install, buyer contact or real customer data; no claim that any founder gate is cleared. Handoff: Jaydeane to work G01–G16 and record dated decisions privately without pasting PII/secrets; Bianca/agents perform post-approval actions in separate assigned lanes and update dated evidence.
- 2026-12-19 21:27 AWST — OpenCode DONE (A13 BACKEND: data integrity, ingestion and runway calculation correctness; feature commit `2f8b45f0c2035f9cfce47c3940fbbff6477f7629` rebased onto `aee31d8`, preserving A12's new `pilot_data.py` `0600` DB mode; claim `d98a1104d4c80cd3128b4c3b0b42fe95ec81eeff`). Files (lane only): `corridor_lifeline/fuel_ingestion.py`, `corridor_lifeline/pilot_data.py`, new `tests/test_ingestion_runway_integrity.py` (25 tests); shared docs updates only in `docs/agent-team/AGENT-COMMS.md` + `docs/agent-team/TASK-BOARD.md`. No auth/CLI/frontend/UI/style/template/deploy code touched and no UI change required; one UI note for deferred Codex lane below.
  - **Real defects fixed:** (1) `runway()` zero/negative burn crashed or invented a negative `hours_to_empty`, and missing/invalid fields raised `KeyError`/`TypeError`; it now validates finite/timestamp/bounds and returns explicit unknown (`hours_to_reserve/hours_to_empty/already_below_reserve = None`, `unknown: true`, reason, no invented number) for zero/negative/non-finite burn, missing/invalid/malformed readings, invalid capacity/reserve bounds, invalid/mismatched confirmed delivery, and overflow. Valid arithmetic/reserve threshold/below-reserve/confirmed-delivery capacity cap unchanged. (2) CSV `parse_csv` row limit counted physical lines (`reader.line_num`), so 600 blank lines or ~251 multiline records falsely rejected a file as >500 while docs say 500 data rows with blank lines skipped; now counts nonblank records while retaining physical start-line row numbers. (3) Header-only / whitespace-only CSV was accepted as 201 imported 0 with no audit row; now rejected atomically at row 1 (`file has no data rows`), and `PilotStore.insert_readings` rejects empty batches. (4) `_num` accepted Python underscore literals like `1_000`; now rejected as non-numbers (comma-grouped `185,000` still accepted). (5) `export_csv` treated truthy string `delivery_confirmed: "no"` as `yes` and did not emit `no` if delivery fields absent; now normalizes confirmation tokens and requires delivery fields for `yes`, preserves all template fields on roundtrip, and neutralizes spreadsheet-formula prefixes across all text/value cells (legacy `site_id`, timestamps, etc.). (6) `audit_record` now rejects whitespace-only actor; existing full 9-field snapshot/SHA-256 hash unchanged. (7) `observation_cutoff()` and `_stamp()` used variable-width `isoformat()` so an exact-zero microsecond timestamp sorted before `.000000` in SQLite text comparisons; both now fixed `timespec='microseconds'` (with UTC `utc_instant` unchanged). (8) `PilotStore.add_audit` now rolls back on execute/commit failure so a failed audit insert cannot leave the connection in a stuck transaction. Out-of-order/mixed-timezone latest selection, future-reading cutoff, atomic rollback on mid-batch audit failure, deterministic duplicate-instant tie-break, and per-row audit completeness are now covered by direct tests.
  - **Tests on final rebased tree (thin/atomic synthetic local data only, Node absent locally):** `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' <venv>/bin/python -m unittest tests.test_ingestion_runway_integrity -v` → **25/25 pass** (0.068s); full `unittest discover -s tests` → **650 tests OK (skipped=9)** (76.999s; all runnable Python pass; the 9 skips are the pre-existing Node-dependent replay/finance tests because local `node` remains missing — frontend unchanged; Node-on-PATH count not re-run here); `python -m py_compile corridor_lifeline/fuel_ingestion.py corridor_lifeline/pilot_data.py tests/test_ingestion_runway_integrity.py` OK; `git diff --check` clean. Feature pushed to `origin/main`; remote `refs/heads/main` verified `2f8b45f0c2035f9cfce47c3940fbbff6477f7629` before this DONE docs commit.
  - **Not done / limits / UI note:** no deployment, DNS, secrets, spend, signups, provider calls, buyer contact, package installs or UI/frontend edits. Cross-upload duplicate re-imports remain allowed by documented contract (deterministic latest-row tie-break; only within-file duplicate `site_id`+UTC instant is rejected); no encrypted backup/restore or live Render verification. **UI need for deferred Codex frontend:** `mining.js`'s pilot hero renders `hours_to_reserve === null` as "Not reached in horizon" (that phrase assumes a horizon, which does not apply to our explicit unknown result for corrupt/missing stored data), whereas `pilot.js` already maps non-finite to "Unavailable"; prefer "Unavailable" / reserve-unavailable wording when `runway.unknown === true` or hours are null. No UI file was changed here.

- 2026-12-19 21:34 AWST — OpenCode CLAIM (A21 backend only, independent adversarial security review; replaces absent A2 Codex report noted in founder-gates G07/G16; pulled `origin/main` first at `b21ad86`): reviewing as an adversary `corridor_lifeline/tenant_auth.py`, `pilot_data.py`, `pilot_admin.py`, `fuel_ingestion.py`, `/api/pilot/*` handlers, pilot-only gating and security headers/logging in `mining_server.py`/`cloud_server.py`. Probing session fixation/expiry/revocation, cookie flags, lockout/rate-limit bypass, cross-tenant ID tampering on every route, CSV parser abuse (oversized/duplicate/malformed/formula-injection on export), audit-trail gaps, error/log leakage, DB file permissions, CSRF/Host/Origin checks and pilot-only bypass paths. Deliverable only new `docs/agent-team/reviews/a21-pilot-backend-security-review.md` (plus this claim/DONE and TASK-BOARD row), ranked P0/P1/P2 findings with file:line refs and proposed fix lane for each, explicit sound checks and unverifiable limits (production host/TLS/live deployment unknown), synthetic examples only. No code under review, frontend/UI/styles/templates, or active-lane files touched (A14 reliability, A15 contract, A18 audit doc, A20 integration test, A10 CLI); no secrets/credentials/PII/customer data; no deployment/DNS/secrets/spend/signups/provider calls/package installs/buyer contact/sending.

- 2026-12-19 21:38 AWST — OpenCode DONE (A19, declare backend dependencies reproducibly; backend/build files only; claim `aee31d854304ee9db00d7699e6e5c6938ea5ac19` rebased onto `bf30128` preserving A18 entry). Commits on `origin/main`: `b21ad861d317938a573ab53efd3ea7bd05744bed` (new `requirements.txt` + `requirements-dev.txt`) and `dc322ff082aa4d8f4c5808076064d6abedaf388f` (requirements comment update recording final verification counts). Files changed: **`requirements.txt`, `requirements-dev.txt`, `AGENT-COMMS.md`, `TASK-BOARD.md` only**; no deploy config (`deploy/`, `render.yaml`, Dockerfiles, `requirements-platform.lock`, Makefile), no frontend/UI, no code, no active-lane files (A10 CLI/scripts, A13 data, A14 reliability, A15 API contract, A17 founder-gates, A18 secret-history audit) touched; no deployment/DNS/secrets/spend/signups/buyer contact/provider calls, synthetic/local only.
  - **Import inventory (AST over `corridor_lifeline/` + `tests/`, excluding stdlib and local modules; initial 142 `.py` files, re-scanned after A13 rebase with identical third-party roots): only two third-party roots exist — `fastapi` (13 imports in 10 files: runtime `corridor_lifeline/api_v1.py` imports `fastapi`, `fastapi.responses`, `fastapi.exceptions`; tests in 9 files import `fastapi.testclient`) and `pydantic` (5 imports in 4 files: runtime `corridor_lifeline/api_v1.py`, `workflow_engine.py`, `workflow_nodes.py`; test `tests/test_workflow_engine.py`). No other third-party package is imported directly; all other imports are stdlib or local `corridor_lifeline`/test modules.** No dynamic importlib third-party imports found except `tests/test_api_v1.py`'s optional `importlib.util.find_spec('fastapi')` guard.
  - **`requirements.txt` (runtime direct floors, justified in comments):** `fastapi>=0.100.0` — first FastAPI release line with Pydantic v2 support; code uses `FastAPI()`, `HTTPException`, `Query`, `RequestValidationError`, `JSONResponse`, `response_model`, `@app.exception_handler`, `@app.middleware('http')`. `pydantic>=2.0` — code uses v2-only `ConfigDict`, `field_validator`, `model_validator(mode='after')`, `model_validate()`, `model_dump(exclude_none=True)`, `FiniteFloat`, `StrictBool`, `StrictInt`.
  - **`requirements-dev.txt` (test-only direct floor, justified in comments):** `httpx>=0.23.0`. Nine test modules import `fastapi.testclient.TestClient`; FastAPI/Starlette do not install an HTTP client for TestClient by default and importing it without `httpx`/`httpx2` raises RuntimeError. No `corridor_lifeline/` runtime module imports httpx; `fastapi`/`pydantic` are already covered by `requirements.txt` (test-only file does not duplicate them). Starlette 1.11.1 emits a non-fatal deprecation warning suggesting `httpx2`; all TestClient tests + full suite pass with resolved httpx 0.29.0.
  - **Fresh-venv verification (outside repo):** created new venv `/private/var/folders/0m/hb36v0d526sdtfyrh3wvf3j00000gn/T/opencode/a19-fresh-venv` with project Python 3.12.16 (fresh pip 26.3). `pip install -r requirements.txt -r requirements-dev.txt` → **exit 0**, installed `fastapi==0.168.3`, `pydantic==2.14.4`, `pydantic_core==2.50.5`, `starlette==1.11.1`, `httpx==0.29.0` (plus transitive annotated-doc/annotated-types/anyio/certifi/h11/httpcore/idna/opentelemetry-api/typing_extensions/typing-inspection; no pip install failure). Ran `PATH=<node-runtime-dir>:$PATH PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' <fresh-venv>/bin/python -m unittest discover -s tests -p 'test_*.py'` → **625 tests OK, 110.164s (exit 0)** on the pre-A13 tree, then after rebasing onto A13/A17/A18 main (`009a99e`) re-ran on the final tree → **650 tests OK, 0 failures, 0 skips, 191.606s (exit 0)** with Node available on PATH (A13's DONE used 9 Node skips when Node was absent; A13 added 25 ingestion/runway tests). `pip install --dry-run -r requirements.txt -r requirements-dev.txt` after the comment update → exit 0; `git diff --check` clean. Fresh-venv verification uses synthetic/local data only; no package install into project/runtime env.
  - **Deploy mismatch flagged (not changed — out of scope):** the repo already has a pre-existing root `requirements-platform.lock` (pinned 20 packages: fastapi==0.166.0, pydantic==2.14.4, starlette==1.10.0, httpx==0.29.0, openpyxl, uvicorn, opentelemetry-api, etc.). `deploy/render/Dockerfile`, `deploy/mining-demo/Dockerfile`, `deploy/workflows/Dockerfile` and `Makefile` install `requirements-platform.lock`, **not** the new `requirements.txt`/`requirements-dev.txt`. That lock already includes fastapi/pydantic/httpx for containers but does not use the new files; leave deploy config untouched per A19 and flag to Bianca/founder for deliberate reconciliation or documentation. No deploy/DNS/secret/spend/buyer action taken. Handoff: Bianca verify; keep `requirements-platform.lock` and new files aligned under an approved deploy follow-up; no frontend work here.
- 2026-12-19 21:33 AWST — OpenCode CLAIM (A20 BACKEND, cross-lane integration proof; assigned by Bianca): pulled `origin/main` first at `b21ad86` (includes A12 auth hardening `e2d8d93`, A13 ingestion/runway `2f8b45f`, A19 dependencies). Adding ONE new file only: `tests/test_pilot_integration_cli_load.py` — integration test that starts the real pilot server on loopback with disposable synthetic temp data (`ATLASIQ_PILOT_ONLY=true`, isolated HOME/data, blank model keys, no monitor, loopback only), provisions a synthetic tenant/user through the real documented path, then drives `scripts/atlasiq` as a subprocess for doctor/health, login, sites, readings dry-run + real add, CSV import dry-run + real import, runway sanity and empty-site unknown/no-invented-number behaviour, export, audit, logout, wrong-password denial and cross-tenant denial with non-leaking errors; and runs `scripts/load_check.py` at modest settings against the merged tree asserting exit 0 with zero errors in its JSON. Add TASK-BOARD row. Do not touch frontend/UI/styles/templates, active-lane files (A14/A15/A18), `scripts/atlasiq`, `cli/`, `scripts/load_check.py`, or existing tests; record any real defect found in those as a ranked gap in DONE instead of fixing it. Synthetic data only; no deployment/DNS/secrets/spend/signups/provider calls/package installs/buyer contact; never print or commit credentials/cookies. Will run exact requested commands with the project Python 3.12 interpreter (`/usr/bin/python3` is 3.9.6 without fastapi/pydantic).


- 2026-12-19 21:41 AWST — OpenCode CLAIM (A22, dependency-declaration drift guard; backend/build only, pulled latest `origin/main` first at `9dcda5c`): add stdlib-only `tests/test_dependency_declaration.py` parsing `requirements.txt`, `requirements-dev.txt` and `requirements-platform.lock` to assert every direct requirement appears in the lock with a pinned version satisfying its floor, no duplicate/conflicting lock pins, and all lock entries are exact pins; run new test + full Python suite and record exact counts. If a mismatch exists, report names/versions and fix only `requirements.txt`/`requirements-dev.txt` comments/floors if appropriate — do NOT edit deploy config/Dockerfiles/Makefile/render.yaml/lock. Files in scope: `tests/test_dependency_declaration.py`, `requirements.txt`, `requirements-dev.txt` (comments/floors only if needed), `AGENT-COMMS.md`, `TASK-BOARD.md`; no frontend/UI/styles/templates, no active-lane files (A10/A14/A15/A18/A20/A21), synthetic/local only, no deployment/DNS/secrets/spend/signups/provider calls/package installs into project env/buyer contact.
- 2026-12-19 21:45 AWST — OpenCode DONE (A15 BACKEND contract and commercial-readiness verification; code/test commit `684a100261ee80d33e1ad842634dedcca1f19df5` rebased onto `6d562c2` after A19/A20/A21/A22, claim `93e4e20`; this DONE docs commit follows on main). Files: new `tests/test_backend_contract.py` (17 tests), new `docs/agent-team/backend-commercial-readiness.md` (route inventory, exact test-proven counts, ranked P0/P1 gaps with proposed lanes, first-paying-pilot backend onboarding checklist, links to A16/A17), minimal 4-line shared-backend fix in `corridor_lifeline/mining_server.py` (pilot malformed/oversized/missing-field JSON 400 now returns `"Invalid request. Check required fields and send one bounded JSON object."` instead of demo/assessment wording; legacy demo wording unchanged), plus required `AGENT-COMMS.md`/`TASK-BOARD.md` row 25. No frontend/UI/styles/templates changed and no UI need found (A13's `mining.js` pilot-hero unknown wording note remains deferred to Codex). Coverage: **13/13** `/api/pilot/*` route-methods plus `/api/health`; happy paths, auth failures (11 protected route-methods × 3 identity classes = 33), Host/Origin/CSRF matrix (5 mutating routes × 6 bad-header cases = 30 plus 2 GET Host), cross-tenant denial (4 foreign-vs-missing selector pairs = 8 indistinguishable 404s plus scoped lists/exports/audit/spoofed body/delete isolation), validation failures (12 manual bodies, 5 bad limits, 10 read paths, 11 malformed CSV cases, 8 delete confirmations, 7 login bodies), malformed JSON (4 routes × 8 bodies = 32 plus 4 wrong content types + 3 empty POST bodies), oversized payloads (4 actual >32,768-byte JSON routes + declared >1,000,000-byte CSV), unknown route/method (11 authenticated + 3 anonymous auth-first + 12 unsupported-method JSON 501), with every error asserting status, JSON content type, stable keys and `request_id`/`X-Request-ID` match/no `Set-Cookie`. **Tests:** `tests.test_backend_contract` → **17/17 pass** (9.826s on final tree); full clean-worktree `unittest discover -s tests` at `5b1a46c` (identical code/test tree to rebased `684a100` plus A22 4-test file added after; A19 requirements + A20/A21/A22 claims add no tests) with Node on PATH and empty provider env → **667 tests ran: 666 passed, 0 skipped, 1 failed** (604 pre-existing + A10 12 + A12 9 + A13 25 + A15 17) — sole failure was pre-existing timing-sensitive `tests/test_mining_build_context.py::test_filtered_sources_import_and_cli_starts_without_private_keys_or_network` (8s subprocess startup deadline expired under concurrent-lane CPU/IO load); isolated rerun of `tests.test_mining_build_context` → **3/3 pass**; earlier clean-worktree run on pre-A13 tree `26cc432` → **642 tests OK, 0 skipped**; final tree adds A22 4-test file (`tests.test_dependency_declaration` **4/4 pass**; combined with A15 **21/21 pass**, final discovery 671); existing frontend `node --test tests/frontend-*.test.cjs` → **88 pass/0 fail** (regression only; no frontend files changed); docs relative links **8/8 resolve**, `git diff --check` clean. **Honest limits/gaps recorded in readiness doc:** no deployment/live TLS/live `ATLASIQ_PILOT_ONLY`/backup-restore/real customer data verified; P0 gaps: production deployment/TLS/flag, encrypted offsite backup+restore, retention/deletion/privacy/encryption/residency, release monitoring/readiness/security acceptance/dependency+digest work (A14/A18/A19 lanes pending); P1 gaps include non-standard 501-instead-of-405 methods/HEAD, client BrokenPipe on very large actual bodies (declared oversize returns 400 JSON; observed actual 1,000,001-byte CSV BrokenPipe), pilot API missing from OpenAPI/no machine bootstrap/pagination, logout requiring `{}` JSON body, roles not enforced (member can delete), cross-upload duplicates/coarse delete, in-process rate limits/single-process SQLite readiness, manual CLI-only account lifecycle. A13 fixed the previously observed header-only-CSV `201 imported:0` gap before rebase. No deployment, DNS, secrets, spend, signups, provider calls, package installs, backup/restore or buyer contact; synthetic local data only. Handoff: Bianca/lead verify on GitHub; P0/P1 owners per readiness doc; green tests are not commercial-release sign-off.
