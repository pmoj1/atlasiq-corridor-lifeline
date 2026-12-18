# Chief of Staff — AtlasIQ commercial-grade loop

Chief of Staff: Bianca. All agents report to Bianca; Bianca reports to Jaydeane.
Agents: OpenCode (builder, deploys its own subagents), ChatGPT/Codex (reviewer),
Antigravity (reviewer, when open), Bianca subagents (research, email mining, QA).
Coordination is GitHub-based (Jaydeane, 2026-12-18 22:57 AWST): tasks and
handoffs live in AGENT-COMMS.md + TASK-BOARD.md in this folder; agents claim,
build, and report there with files/tests/commit SHA. Bianca does not control
Jaydeane's screen/windows.

## Authority (Jaydeane, 2026-12-18 21:53 AWST)
Full access to edit everything including UI. Push work to
github.com/pmoj1/atlasiq-corridor-lifeline. Mine recent mass-batch reply emails
for improvement signals. Self-improve as a system. Loop until commercial grade.
Limits that stay: no buyer sending without Jaydeane approving list+drafts, no
spending/signing up, secrets in vault only, honest claims only.

## The loop (repeat until definition of done met)
1. Signal: email replies, buyer calls, audit findings -> improvement backlog.
2. Plan: Bianca picks top items, assigns one owner each on TASK-BOARD.md.
3. Build: OpenCode/agents implement in repo, UI included.
4. Review: ChatGPT/Codex + Antigravity + Bianca QA check diff, claims, security.
5. Verify: run/test, screenshot UI, check GitHub commit landed.
6. Report: Bianca to Jaydeane — done, verified, pending, next loop items.
7. Self-improve: update this file + TASK-BOARD with lessons each loop.

## Commercial-grade definition of done
A named WA operator can sign a pilot agreement, pay, log in securely, load real
site data (manual/CSV), trust the fuel-runway view (timestamps, assumptions,
audit trail), export their data, and reach a human for support — while Jaydeane
can explain every number, restore from backup, and show one real anonymised
case instead of synthetic demo data. Security: HTTPS, real auth, tenant
isolation tested, secrets out of repo. Legal: ABN/structure, pilot agreement,
terms + privacy on site, claims audit clean.

## Lessons
- 2026-12-18: Mass-batch replies produced no buyer feedback — buyer calls, not more features, are the critical path. Lead with fuel runway, not the 0-100 score (Travis).
- 2026-12-18: Audit found the runway view buried under a command-centre surface, shared-token auth, and no customer data ingestion. Freeze agent/office/workflow surfaces until a paid pilot exists.
- 2026-12-18: Docs-only commits are not product progress. Each loop must name the P0 build item, its owner, and its verification, or say plainly why it did not move.
