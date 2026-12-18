# Task Board

## Goal
AtlasIQ commercial-ready + pilots onboard (Jaydeane, 2026-12-18 21:39 AWST)

## Tasks
| # | Task | Owner | Status | Result / files / verification |
|---|------|-------|--------|-------------------------------|
| 1 | Agent Team folder + rules | Bianca | Done 2026-12-18 | README.md + this board |
| 2 | Pilot offer one-pager + onboarding checklist | Bianca subagent | Done 2026-12-18 | atlasiq-pilot-offer.md — founder pilot $2,950 / standard $4,950 proposal, 4 weeks |
| 3 | Commercial-readiness audit plan | Bianca subagent | Done 2026-12-18 | atlasiq-commercial-readiness.md — P0/P1/P2, 4-week sequence |
| 4 | Pilot pipeline next 14 days | Bianca subagent | Done 2026-12-18 | atlasiq-pilot-pipeline.md — dedupe 119 vs 201, batch 1 21-23 Dec |
| 5 | Repo audit: where code lives, gaps, top fixes | Bianca subagent (OpenCode output not yet in repo) | Done 2026-12-18 22:00 | _audit-repo-ui.md + chief-of-staff-loop.md pushed 174b198; OpenCode desktop prompted 21:41, no code commit from it yet |
| 6 | Reviewer pass on audit + offer | Antigravity | Pending — app not open yet | Open Antigravity, Bianca prompts it |
| 7 | Research/writing second opinion | ChatGPT app | Pending | Bianca prompts when audit lands |
| 8 | P0: per-user auth + tenant isolation (replace shared token) | OpenCode HTTP owner; separate security-core owner | Verified locally; GitHub auth blocked | `/api/pilot/*` per-user sessions isolated from shared demo; tenant-scoped storage/audit and CSRF/Host/Origin tests. Generic 401 account-lockout response. Independent audit/timestamp/future-date P1s fixed and re-reviewed. No deployment; see comms |
| 9 | P0: CSV/manual fuel-data ingestion + validation + export + audit trail | OpenCode HTTP owner | Verified locally; GitHub auth blocked | Manual/CSV routes, atomic rejection/rollback, row errors, measured-at runway, CSV export, audit. Parser/formula-safe export/huge-integer validation hardened and independently checked. Re-import not idempotent. No real customer data |
| 10 | P0: pilot-mode runway-first UI, hide agent/office surfaces | OpenCode UI owner; lead browser QA | Verified locally; GitHub auth blocked | Existing `?pilot=1` remains synthetic demo. NEW `/pilot` uses only tenant APIs: login/manual/CSV/site runway/export/logout; no demo fallback. Chromium smoke and independent portal review passed; screenshot/evidence `docs/pilot-portal-browser-qa.md`. 74 frontend tests passed. Not deployed/customer-ready |
| 11 | P0: backups/restore test, secret-scan history, atlasiqco.com claims check | OpenCode backup owner; claims owner | Local helper/drill/history complete in bounded scope; production gates blocked | 20 synthetic WAL/restore/failure tests passed and independently rerun; no production database. Full advertised refs scanned: 1,796 text blobs/52 local reachable commits, known fixtures only under configured patterns. Website TLS hostname validation failed; current policies unverified, no bypass. Encrypted offsite automation and production recovery still blocked |

## Log
- 2026-12-18 21:26 AWST — Jaydeane: coordinate Antigravity, ChatGPT, OpenCode, Muse on one repo.
- 2026-12-18 21:39 AWST — Mission set: AtlasIQ commercial-ready, pilots onboard. API route dropped.
- 2026-12-18 21:41 AWST — OpenCode prompted in desktop app, status Working. Three Bianca subagents delivered tasks 2-4, files copied into Agent Team on Jay's SSD.
- 2026-12-18 22:14 AWST — Chief-of-staff loop: no new AtlasIQ Gmail replies since 16:20 Thomas Lenette scheduling email (already mined); GitHub head 174b198 (docs only, no OpenCode code yet); P0 backlog assigned tasks 8-11. Local code build/test paused pending Jaydeane approval to run the local repo copy. Next loop: start task 9 spec/build once approved, chase OpenCode audit output.
- 2026-12-18 22:20 AWST — Loop: no new Gmail replies since 16:20 Thomas Lenette; GitHub head c64601c docs-only, still no OpenCode code commit. Built P0-2 ingestion core (8/8 tests), claims check + secret scan done (task 11 partial). Next: P0-1 auth/tenant isolation, then wire ingestion; verify sk-like test strings; backups/restore.
- 2026-12-18 22:26 AWST — Loop: no new Gmail replies since 16:20 Thomas Lenette; GitHub head 57d8f8e (ingestion core, prior loop). OpenCode + ChatGPT running on Mac but window-control approval card timed out, so neither could be checked/prompted this run — needs Jaydeane to approve the card or next loop retries. Built P0-1 auth/tenant core (7/7 tests, 15/15 with ingestion). Next: wire tenant_auth + fuel_ingestion into HTTP routes behind existing Host/CSRF checks; runway-first pilot UI (task 10); verify sk-like test strings + backups (task 11).
- 2026-12-18 22:27 AWST — Loop: re-verified 15/15 auth+ingestion tests, sk-like strings confirmed fixtures, committing/pushing tenant_auth core. Mac window control still approval-gated; OpenCode/Codex not prompted. Next: HTTP wiring of auth+ingestion, runway-first UI.
- 2026-12-18 22:50 AWST — Task 10 built by OpenCode (runway-first pilot-mode UI): `?pilot=1` runway hero with assumptions/timestamps/stale badge and one-tap non-cumulative what-ifs; agent/office/workflow/investigation/source/operations/map/replay surfaces hidden and initialisation-guarded; honest prototype/synthetic labels; docs + 15 new frontend tests. Verified: Python 489 OK, Node 46 pass, JS syntax OK, local server smoke + scenario API 201; Codex CLI review blockers fixed. HTTP auth/ingestion wiring and server-side `/office/`/API gating remain Bianca's next task; rendered browser QA pending.
- 2026-12-18 22:58 AWST — Loop (GitHub-based per Jaydeane 22:57, no screen control): no new commits since 21d7a2e (22:26), no new Gmail replies since 16:20 Thomas Lenette. Re-verified 15/15 tests; auth+ingestion confirmed still unwired to HTTP. Created AGENT-COMMS.md protocol + assignments: A1 OpenCode HTTP wiring, A2 Codex security review, A3 OpenCode runway UI after A1, A4 Bianca backups/history scan. Agents must pull, claim, report in AGENT-COMMS.md.

## Founder-authorized continuation wave — 18 December 2026
One owner per lane; lead alone owns this board, comms, integration commits and publication.
| Lane | Owner | State | Scope |
|---|---|---|---|
| HTTP wiring (#8/#9, A1) | OpenCode HTTP specialist | Independently verified locally | Per-user routes built; audit/timestamp/future-date/Unicode review defects resolved; 30 targeted checks passed independently |
| Runway UI (#10, A3) | OpenCode UI specialist | Independently verified locally | Tenant portal + legacy demo fixes; 74 frontend tests; lead rendered fixture smoke passed; both P2 fixes re-reviewed |
| Security fixes (A2) | OpenCode security specialist | Built locally | Core hardening + 35 focused tests; independent HTTP review supplied blockers |
| Backup/history (#11, A4) | OpenCode backup specialist | Verified locally, production blocked | 20 synthetic tests independently rerun; full advertised history redacted scan; no production database |
| Buyer top20 | OpenCode buyer specialist | Prepared; founder approval required | 65 source rows screened, 20 organisations ranked privately, five unsent drafts; public PII-free methodology only. Contactability/replies unverified; no sending |
| Claims | OpenCode claims specialist | Review artifacts complete | Evidence register/public gates; private data-handling draft NOT for Git publication; website TLS unverified |

## Wave 2 commercial-hardening wave — 18 December 2026
One owner per lane; lead owns review assignment, integration, commits and publication. All work local only; no customer data, sending, spending or deployment.
| Lane | Owner | State | Scope / result |
|---|---|---|---|
| W2-A data lifecycle + headers | OpenCode backend specialist; lead review | Verified locally; independent review pending | Tenant-scoped `DELETE /api/pilot/sites/{site_id}/readings` requires session + Host/Origin/CSRF + exact JSON confirm; transaction + `data_deletion` audit, rollback on failure, indistinguishable 404, no cross-tenant deletion. `Server: AtlasIQ` (no Python version), Permissions-Policy on HTML/JSON/SSE, HTTPS-only HSTS; CSP/office preserved. `test_pilot_http.py` 31 pass; full suite 560 pass |
| W2-B portal accessibility/mobile | OpenCode UI specialist; lead browser QA + follow-up fix | Verified locally; independent review pending | Landmarks, labels/fieldsets, autocomplete, live regions, field/error focus management, SR runway summary, 44px targets, 390px single-column/reduced-motion/AA tokens. 30 portal tests (+6), 80 frontend pass. Lead Chromium 32/32 checks incl. keyboard login/logout, 390px no overflow, CSV errors, tenant switch. Follow-up: clear hidden SR summary on logout |
| W2-C production operations runbook | OpenCode release specialist; lead check | Docs complete; founder gates open | `docs/operations-runbook.md` + continuation: topology/trust boundaries, SHA/health checks and limits, deployment/rollback sequence, per-DB backup + quiesce caveat, proposed encrypted offsite retention/RPO/RTO, new-path restore rehearsal, monitoring/incident/lifecycle, 12 open gates. No deployment/backup/restore executed |
| W2-D provider rights + claims/website | OpenCode claims specialist; lead check | Docs complete; rights/TLS blocked | `provider-rights-register.md` + claims continuation: all enabled providers classified (Open-Meteo/VicEmergency/BOM blocked; others needs review; only permissive vendored notices cleared subject to sign-off). Read-only HTTPS checks confirm apex exit 35, www exit 60 (`*.netlify.app` mismatch); no bypass; no permission invented |

Wave 2 log: 2026-12-18 — Lead verified 560 Python tests, 80 frontend tests, OpenAPI check, syntax/diff/link/secret scans, real Chromium 32/32; browser evidence appended to `docs/pilot-portal-browser-qa.md`. Push remains blocked by missing GitHub write authentication; remote `main` unchanged at `265317d`. Commercial gates in `CONTINUATION-ACCEPTANCE.md` remain open; this wave is not production or compliance certification.
