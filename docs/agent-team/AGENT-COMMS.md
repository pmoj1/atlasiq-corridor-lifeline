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
