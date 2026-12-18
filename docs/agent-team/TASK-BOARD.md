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
| 8 | P0: per-user auth + tenant isolation (replace shared token) | Bianca (Mac window control approval timed out; OpenCode/Codex not prompted this loop) | Core done 2026-12-18 22:26, HTTP wiring pending | corridor_lifeline/tenant_auth.py + tests/test_tenant_auth.py (7/7 pass): PBKDF2 passwords, hashed session tokens, lockout, require_tenant URL-tamper guard, auth audit. NOT wired to MiningService routes yet; shared token still gates server |
| 9 | P0: CSV/manual fuel-data ingestion + validation + export + audit trail | Bianca (OpenCode no commit yet) | Core done 2026-12-18 22:20, wiring pending P0-1 auth | corridor_lifeline/fuel_ingestion.py + tests/test_fuel_ingestion.py (8/8 pass): CSV template/parse, row errors, runway w/ confirmed-delivery rule, export, audit_record. NOT wired to HTTP until per-user auth/tenant isolation lands |
| 10 | P0: pilot-mode runway-first UI, hide agent/office surfaces | OpenCode build, Bianca QA | Built — tests pass 2026-12-18 22:50 AWST; awaiting Bianca QA + HTTP wiring | `corridor_lifeline/dashboard_assets/{mining.html,mining.css,mining.js,atlas-navigation.js,atlas-glass.css,workspace.js,workflows.js,map-controls.js,live-agents.js,mining-map.mjs}` + `docs/pilot-mode-ui.md` + `tests/frontend-pilot-mode.test.cjs`. Activation `/?pilot=1`; hero shows hours to reserve, AWST reserve time, tank/reserve bar, assumptions, timestamp + stale/edited badge, one-tap what-ifs; hides/freezes agent/office/workflow/investigation/sources/operations/map/replay surfaces client-side; honest synthetic/prototype labels. Verified: Python 489 tests OK, Node 46 pass, JS syntax OK, local server smoke + scenario API 201; Codex review defects fixed. Not included: server-side `/office/`/API gating, wired auth/ingestion UI, rendered browser QA |
| 11 | P0: backups/restore test, secret-scan history, atlasiqco.com claims check | Bianca | Claims+secret scan done 2026-12-18 22:20; backups still unknown | atlasiqco.com honest (prototype, not prediction) but no fuel-runway positioning, no terms/privacy visible. Tracked-file secret scan: 0 AWS/GitHub/private-key; 2 sk-like in tests/test_mining_credentials.py verified 22:27 as test fixtures (sk-test…/sk-repl…), no rotation needed. History scan + backups still pending |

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
| HTTP wiring (#8/#9, A1) | OpenCode HTTP specialist | Claimed | Recover existing uncommitted wiring by copy; HTTP tenant/security tests |
| Runway UI (#10, A3) | OpenCode UI specialist | Claimed | Verify prior UI checkpoint and add isolated evidence/tests; lead publishes |
| Security fixes (A2) | OpenCode security specialist | Claimed | tenant_auth.py + fuel_ingestion.py and their unit tests only |
| Backup/history (#11, A4) | OpenCode backup specialist | Claimed by founder reassignment | Synthetic restore drill, redacted history scan; no production database |
| Buyer top20 | OpenCode buyer specialist | Claimed | Private preparation only, no sending; no PII in Git |
| Claims | OpenCode claims specialist | Claimed | Evidence-based claims/privacy/readiness review; no website deployment |
