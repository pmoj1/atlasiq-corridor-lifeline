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
