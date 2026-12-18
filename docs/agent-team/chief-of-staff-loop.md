# AtlasIQ — Chief-of-Staff Commercial-Grade Loop

Consolidated 2026-12-18 by Bianca chief-of-staff coordinator. Jaydeane authorised full edit access incl. UI; external sends/spend/credentials/legal still need his approval. Honest claims only: solo prototype, synthetic demo, no customers yet.

## Top improvements (from email signals + repo/UI audit)

1. **Buyers, not investors.** Zero replies from site supply/logistics/fuel managers; batch hit investors/associations/govt. Pause investor outreach until traction (Purpose Ventures + Matt Macfarlane: too early, re-approach with commercial traction).
2. **Runway-first product + message.** Travis (17 Dec): lead "38 hours of fuel left before reserve, here are your options", not 0–100 score. Audit: "runway" appears nowhere in fuel UI — build runway hero screen, score as supporting context.
3. **Real-data ingestion P0.** No CSV/upload/manual customer-data path exists; pilot week-1 promise has no product behind it. Build manual form + CSV, validation, audit trail, export.
4. **Auth/tenant isolation P0.** One shared workspace token; repo security audit (10 Dec): not approved for customer data/production. Per-user accounts + isolation test before any pilot data.
5. **Pilot-mode UI.** Hide chief-of-staff/office/workflow sprawl; 5-item nav, assumptions inline, timestamps, <15 min/day data entry, trust furniture (terms/privacy/support).
6. **One real anonymised case** replaces synthetic demo; charge first pilot ($2,950 founder/$4,950 standard proposal); 20 buyer calls before more build; mining-ops co-founder/adviser.
7. **Warm paths:** Bloom Thomas Lenette + Brandon mentorship (back Perth 18 Jan), Jasmin Ward Launchpad interview — Jaydeane approves replies.
8. **Ops unknowns to close:** backups/restore test, secret scan of public repo history, data residency (Render Singapore), atlasiqco.com claims audit, real clone (~/workspace/atlasiq-repo is empty shell).

---

## Loop design (full)

# AtlasIQ — Commercial-Grade Loop Design

**Date:** 18 December 2026
**Owner:** Bianca (chief-of-staff coordinator) for Jaydeane Huni, solo founder, Perth
**Mission:** AtlasIQ commercial-ready + pilots onboard
**Repo (one source of truth for code):** github.com/pmoj1/atlasiq-corridor-lifeline
**Task board:** `docs/agent-team/TASK-BOARD.md` in repo; Agent Team folder in Obsidian vault `111 v2` on Jay's SSD
**Inputs read:** `atlasiq-commercial-readiness.md`, `atlasiq-pilot-offer.md`, `atlasiq-pilot-pipeline.md`

> **Honest baseline — never drift from this:** Working solo-built prototype for WA mining/freight fuel-supply corridor risk. Runway view (hours of fuel before reserve, with options) leads; 0–100 risk score is supporting detail. Demo uses **synthetic data. No customers, no pilots, no revenue, no backers yet.** Pilot proposal: 4 weeks, one site/one corridor, founder pilot $2,950 / standard $4,950 AUD ex GST (proposal, not yet validated by a buyer). Travis rule: 20 buyer calls, lead with pain/runway not score, charge for the pilot, replace synthetic demo with one real anonymised case.
>
> This loop exists to close the gap between that baseline and a paid pilot — without inventing traction, burning the lead list, or spending Jaydeane's scarce hours (AMPM shifts, tuition $13,000 due 28 Feb 2027, ~30–45 min/day available for AtlasIQ admin) on agent theatre.

---

## (a) Commercial-grade definition of done — testable criteria

"Commercial-grade" for AtlasIQ does **not** mean enterprise-grade. It means: *a named WA operator can sign, pay, log in, enter their data, trust the runway number, export their data, and reach a human — and Jaydeane can explain every number and restore from backup.* (Per commercial-readiness doc.) Anything beyond that is P1/P2 and must not block a pilot.

A criterion counts as done only when there is **evidence linked on the task board** (commit SHA, screenshot, test output, URL, signed doc). "Agent says done" is not done.

### A1. Product — pilot-shaped
| # | Criterion | Test / evidence |
|---|---|---|
| P-1 | One pilot use case in one sentence: one site, one corridor, daily runway view, 4 weeks, vs. what actually happened | Sentence on task board + in pilot one-pager; no other use case in scope |
| P-2 | Runway view is hero screen; risk score is secondary | Screenshot of logged-in pilot view; score does not appear above runway |
| P-3 | Single tenant/site works with zero code changes per customer | Create a second test site via config/UI only; record steps |
| P-4 | Login exists; pilot users see only their own site | Two test accounts; account A cannot open account B's site by URL change (test logged) |
| P-5 | Empty + error states are plain-English, no stack traces | Screenshots: no data, bad CSV, missing burn rate |
| P-6 | Every number shows "last updated" timestamp | Screenshot; timestamp changes after data entry |
| P-7 | Assumptions visible next to outputs (burn rate, capacity, reserve) | Screenshot; a non-technical reader can sanity-check in <30s |
| P-8 | Runway calculation documented in plain English (inputs, formula, assumptions) | `docs/runway-calculation.md` in repo; Jaydeane can explain it aloud without notes |

### A2. Data ingestion — the real product risk
| # | Criterion | Test / evidence |
|---|---|---|
| D-1 | Pilot data path decided: manual form + CSV upload only. No SAP/telemetry/fuel-card integrations pre-pilot | Decision recorded; no integration code merged |
| D-2 | Minimum data set defined: capacity, current level, daily burn, scheduled deliveries, reserve threshold, corridor status inputs | Template CSV in repo + onboarding checklist matches it exactly |
| D-3 | Validation rejects negative levels, burn > capacity, bad dates — plain-English errors | Test cases (automated or scripted manual) with pass log |
| D-4 | Audit trail: who entered/changed what, when | Change a value; audit log shows old → new, user, timestamp |
| D-5 | Pilot customer can export all their data as CSV any time | Export file downloaded and opened; contents match screen |
| D-6 | Demo data is either one real anonymised case **or** clearly labelled realistic/synthetic scenario | Label visible on demo screen + one-pager; synthetic never presented as real |

### A3. Security & privacy — minimum credible bar
| # | Criterion | Test / evidence |
|---|---|---|
| S-1 | HTTPS everywhere, no mixed content | Live URL checked; browser padlock, no warnings |
| S-2 | Auth via real provider/library; passwords never hand-rolled, never in repo/chat | Provider named on board; repo secret scan clean |
| S-3 | Secrets in env vars/vault only; git history scanned; leaked keys rotated | Scan output linked; rotation logged if any found |
| S-4 | Tenant isolation tested (see P-4) | Test log linked |
| S-5 | Automated backups + **one restore actually tested** | Restore date, target, and verification screenshot/log |
| S-6 | No known-critical dependency vulnerabilities (or triaged in writing) | `npm audit`/equivalent output linked, dated |
| S-7 | Data residency answerable in one sentence (provider + region) | Sentence in pilot FAQ/one-pager appendix |
| S-8 | Privacy basics: collect only what's needed, no data selling | Privacy policy live (see L-3) |

### A4. Legal & commercial basics (Australia)
| # | Criterion | Test / evidence |
|---|---|---|
| L-1 | ABN + structure confirmed (sole trader vs company, accountant advice) | ABN recorded privately (not in public repo); decision logged |
| L-2 | Pilot agreement template 1–3 pages: scope, 4-week term, fee, data ownership (theirs), confidentiality, liability cap, termination, no guarantee of supply decisions; lawyer-reviewed once | Template file + review date; reuse for every pilot |
| L-3 | Terms of use + privacy policy live on atlasiqco.com | URLs return 200; dated |
| L-4 | Website claims audit passed: no implied customers/pilots/backers/accuracy not supportable; "prototype / pilot program" framing | Audit checklist signed off by Bianca + Jaydeane; screenshots archived |
| L-5 | Insurance position known (PI/public liability quotes sought before signing a mining customer) | Quote or written "not yet, trigger = first signature" note |
| L-6 | IP/name check: code ownership confirmed; "AtlasIQ" trademark/domain conflict check done | Check date + result logged |
| L-7 | Invoice path works: ABN on invoice, GST position confirmed, bank details/payment link ready. No self-serve checkout needed | Test invoice generated (not sent) and reviewed |

### A5. Pricing, support, demo
| # | Criterion | Test / evidence |
|---|---|---|
| C-1 | Pilot price decided and charged: founder $2,950 / standard $4,950 proposal, 50% kickoff / 50% week-4 review, labelled proposal until buyer validates | One-pager matches; no agent quotes a different price |
| C-2 | Post-pilot hypothesis written (from $1,500/site/month) and labelled hypothesis | One-pager wording checked |
| C-3 | Support email on domain, monitored; response promise Jaydeane can keep solo (e.g. same business day) | Test email sent/received; promise written in pilot agreement |
| C-4 | Uptime/error alerting to Jaydeane's phone (free tier OK) | Test alert received |
| C-5 | One-page pilot runbook: onboarding, weekly check-in agenda, success definition, end-of-pilot report template | File in Agent Team folder; used in rehearsal |
| C-6 | 10-minute demo script: pain → runway → score last; practised aloud | Script file + date rehearsed; demo env resets cleanly, no dev credentials visible |
| C-7 | Pilot success criteria pre-agreed template: accuracy ±10% on ≥80% of shadow days, ≥1 decision faster/different (named by client), <15 min/day client effort | In one-pager + agreement; measured daily in pilot |

### A6. Buyer evidence — the gate that matters most
Commercial-ready is **not** declared on code alone. All of:
- [ ] 20 buyer calls attempted per plan (batches approved by Jaydeane; calls logged with exact words, owner, budget path, last-shutdown story).
- [ ] At least 5 qualified (real corridor pain + named owner + budget path) **or** a written finding that the pain/owner hypothesis is wrong, with pivot decision by Jaydeane.
- [ ] At least 3 pilot conversations held; at least 1 paid pilot signed **or** clear no-with-reason logged for each.
- [ ] One real anonymised case (from pilot or buyer-shared numbers with permission) replaces synthetic demo — or demo remains explicitly labelled synthetic.
- [ ] No claim anywhere (site, deck, LinkedIn, email) exceeds this evidence.

**Explicitly NOT required for commercial-grade (P2, do not build):** telemetry/IoT, SAP/ERP connectors, fuel-supplier APIs, ML forecasting, mobile app, self-serve signup, Stripe billing, SSO/SAML, SOC 2, multi-region, formal pen test. Building any of these before a paid pilot is a loop violation unless Jaydeane approves in writing with buyer evidence attached.

**Declaration rule:** Bianca may declare "commercial-ready for first paid pilot" only when every P0 row above has linked evidence and Jaydeane signs off. Partial = "pilot-ready except X", naming X. Never round up.

---

## (b) Iteration loop — cadence, roles, claim/verify/report, self-improvement

### B1. Cadence (built around shifts + Christmas + tuition)
| Rhythm | When | What happens | Jaydeane time |
|---|---|---|---|
| **Daily micro-loop** | Each working day, ~15 min | Reply triage (pipeline buckets 1–7), task board check, unblock one thing | 15 min max; Bianca prepares, Jaydeane approves |
| **Iteration (sprint)** | **1 week**, Mon–Sun Perth. 24–27 Dec: no sends, loop paused except reply triage | One iteration goal, max 3 active tasks, demo/evidence at end | 1× 30-min planning/retro, async OK |
| **Buyer batch** | Tue–Thu mornings Perth, human-paced | Approved outreach batch only (batch 1 = top 20, after dedupe 119 vs ~201) | Approve list + first 5 drafts before any send |
| **Weekly review** | Sunday or Monday, 30 min | Metrics dashboard (section e), retro, rule updates, next iteration goal | 30 min; Bianca writes it up |
| **Pilot loop (when live)** | Daily in pilot weeks 2–3 | Runway figure sent, discrepancy logged, accuracy tracked vs ±10% | <15 min/day client; Jaydeane same-day fixes |

Hard caps: **max 3 tasks in progress** across all agents; **max 1 outreach batch in flight**; product work must not cannibalise buyer-call time — calls are the critical path (Travis). If Jaydeane has a shift-heavy week, the loop shrinks to reply triage + one task. Shrinking is success, not failure.

### B2. Roles per agent (one repo, no overlapping writes)
| Agent | Role | Owns | Must never |
|---|---|---|---|
| **Jaydeane** | Founder / final approver | Pilot conversations, pricing, sending, spending, legal, buyer calls, demo delivery | Be asked to copy-paste between agents as the integration layer |
| **Bianca** (Muse, chief of staff) | Coordinator: task board, sequencing, quality gates, metrics, retro, escalations | `TASK-BOARD.md`, loop rules, dashboard, approval packets for Jaydeane | Send/spend/sign on Jaydeane's behalf without explicit approval for that exact action |
| **OpenCode** (Mac, parallel subagents, terminal) | Builder: repo audit, code changes, tests, data ingestion, auth/tenant isolation, CSV/export, backups | Code in repo via branches/PRs or clearly-scoped commits; `atlasiq-repo-audit.md` | Push unreviewed changes to main that touch auth/data/pricing/claims; store passwords anywhere except Jaydeane's vault; create accounts in Jaydeane's name without approval |
| **ChatGPT app / Codex** | Second opinion: research, writing review, code review, alternative implementation checks | Review notes linked on board; independent check of calculations/claims | Be treated as source of truth over repo/board; duplicate OpenCode's claimed task |
| **Antigravity** | Reviewer pass: UI/UX, demo flow, audit + offer critique, visual polish | Review findings with screenshots; UI fixes only on claimed tasks | Rewrite product scope or claims without Bianca gate |
| **Muse subagents** (spawned by Bianca) | Bounded research/writing/audit tasks (like this doc, pilot offer, pipeline) | One deliverable file per task, evidence-linked | Contact anyone externally; invent customers/metrics; write outside assigned file without instruction |

**Single-writer rule:** each file/module has one claiming agent at a time. Others review, they don't co-edit. Git is the merge point; the Agent Team folder in `111 v2` mirrors board/docs for Jaydeane's Obsidian view — repo wins on conflict, Bianca reconciles.

### B3. Claim / verify / report protocol
Every task on `docs/agent-team/TASK-BOARD.md` moves through exactly these states:

```
Proposed → Claimed → In progress → In review → Verified → Done
                     ↘ Blocked (reason + who unblocks) ↗
                     ↘ Escalated to Jaydeane (section d)
```

1. **Propose:** Anyone may propose. Format: title, why (buyer evidence or P0 criterion ID from section a), definition of done (testable), owner suggestion, size (S ≤2h agent time / M ≤1 day / L = split it). No "improve product" tasks — every task maps to a criterion ID or a buyer-call finding.
2. **Claim:** Owner writes name + date/time (AWST) + branch/file scope on the board **before** starting. Unclaimed work doesn't happen; duplicate claims = Bianca arbitrates, loser reviews instead. This is the anti-duplicate rule Jaydeane set for accelerator applications, applied to everything.
3. **Work:** Small commits, descriptive messages. No secrets in commits. Synthetic data labelled. Claims copy changes flagged for honesty gate (section c).
4. **Report:** Owner posts: what changed, evidence links (commit SHA, test output, screenshot, URL), what was *not* done, risks. "Done" without evidence = back to In progress.
5. **Verify:** A *different* agent (or Bianca) checks evidence against the definition of done and the quality gates. Verifier signs with name + date. Self-verification is invalid for P0 criteria, security, claims, and anything buyer-facing.
6. **Done:** Bianca updates board + dashboard, archives evidence. Jaydeane sees a one-line summary in the weekly review — not a wall of agent logs.

**Approval packets:** Anything needing Jaydeane arrives as one packet: decision needed, options (max 3), Bianca's recommendation, exact draft/list/price to approve, deadline, what happens if no reply (default = nothing sent/spent). One packet per decision; never drip-feed.

### B4. Self-improvement mechanism — retro after each iteration
At the end of every 1-week iteration, Bianca runs a 30-minute retro (async doc is fine) and **updates the rules, not just the task list**:

1. **Evidence review:** Dashboard vs targets (section e). Which P0 criteria closed? Buyer calls held? Reply rate? Accuracy/discrepancies if piloting?
2. **Three questions, answered in writing:** What produced buyer evidence? What produced only agent output? What surprised us (buyer words > agent opinions)?
3. **Kill / fix / keep:** One thing to stop (e.g. score-led email — already killed), one process fix, one thing to keep. Max one rule change per retro unless something is actively harmful — rule churn is its own failure mode.
4. **Rule updates land in this file** (or board header) with date + reason + evidence. Example format: `2026-12-28: Batch size capped at 20 — batch 1 reply rate X% < 10% kill rule (pipeline doc).`
5. **Kill/adjust triggers pre-agreed:** Batch 1 reply rate <10% after follow-up → stop, fix list/message before batch 2. Two iterations with zero buyer conversations → product work freezes, all effort to calls/intros (Bloom, Travis network, ECU). Any honesty-gate failure → all external copy re-audited before next send.
6. **Memory:** Retro notes append to `docs/agent-team/RETRO-LOG.md`. Agents read the last retro + current rules before claiming work. Repeated mistake by same agent twice → that task type gets a checklist or moves to another agent.

The loop improves by *deleting* work that doesn't produce buyer evidence, not by adding agents. Adding a sixth agent is an escalation, not an iteration.

---

## (c) Quality gates

No task reaches Verified unless its gates pass. Gates are checklists, not vibes; verifier ticks each line or sends it back.

### C1. Code gate
- [ ] Change maps to a claimed task + criterion ID; scope didn't creep.
- [ ] Tests pass (or manual test log attached where no automated tests exist yet — and a task to add them for runway calc + validation + tenant isolation).
- [ ] Runway calculation changes: unit tests cover reserve threshold, zero/negative burn, delivery in transit, burn spike; plain-English doc updated in same commit.
- [ ] No secrets, no real customer data, no credentials in diff or history.
- [ ] Dependencies: audit clean/triaged; new dependency justified in one line (solo founder maintains this).
- [ ] Rollback known: revert commit or restore path noted.

### C2. UI / demo gate
- [ ] Runway first, score second, assumptions + last-updated visible (P-2/P-6/P-7).
- [ ] Empty/error states checked; works on the screen size a fuel manager actually uses; no lorem ipsum, no broken links.
- [ ] Demo resets cleanly; synthetic/real-anonymised label correct (D-6).
- [ ] Jaydeane can demo it in 10 minutes without agent help — rehearsed, not assumed.

### C3. Security gate
- [ ] Auth/tenant/data changes: isolation re-tested (P-4), audit trail intact (D-4), export still works (D-5).
- [ ] HTTPS, secret scan, dependency audit current (S-1/S-3/S-6).
- [ ] Backup/restore status current before any pilot data lands (S-5).
- [ ] Privacy: no new personal/site data collected without purpose + policy update.

### C4. Claims-honesty gate (applies to site, deck, one-pager, LinkedIn, emails, applications)
- [ ] No customers, pilots, revenue, backers, partners, or accuracy claims that don't exist. "First 3 founder pilots" is the honest frame until signed.
- [ ] Synthetic data labelled; anonymised case only with written permission; named reference only if success criteria met + agreed.
- [ ] Runway/pain leads; score never the headline; price always "proposal until confirmed in writing" pre-signature.
- [ ] LinkedIn/program claims: badges/courses/projects only; program membership only after acceptance; never list Anthropic/Microsoft/etc. as employers or backers.
- [ ] Verifier is not the author. Jaydeane approves final external wording.

### C5. Buyer-evidence gate
- [ ] Outreach list deduped (119 vs ~201), scored (role/company/corridor/reachability/warmth), top-20 approved by Jaydeane; first 5 drafts approved.
- [ ] Every message personalised to site/corridor, one question about their last corridor shutdown, no deck/CV/score attached unless asked.
- [ ] Replies triaged into pipeline buckets 1–7 within one working day; exact words logged; declines stop permanently, no re-pitch.
- [ ] Calls logged same day: last-shutdown story, cost, 2am owner, workaround, budget owner, verbatim quotes. No log = call didn't happen for loop purposes.
- [ ] Pilot offers, pricing, dates quoted by Jaydeane only.

**Gate failure handling:** Task returns to In progress with the failed line named. Two failures on same gate → retro item + checklist update. Honesty or security gate failure on something already sent/published → escalate to Jaydeane same day with correction draft.

---

## (d) Stop / escalate conditions — Jaydeane approval required

Agents **stop and escalate** (approval packet, section B3) before any of:

| Area | Stop triggers (examples, not exhaustive) |
|---|---|
| **Spending** | Any spend >$0: hosting upgrades, domains, tools, ads, course/cert fees, insurance, lawyer/accountant, pilot costs. Also free trials that auto-charge, and anything touching tuition savings. State amount, recurrence, cancellation path. |
| **Sending / publishing** | Any email, LinkedIn message/connect batch, application submission, website publish, social post, or reply sent as Jaydeane/AtlasIQ. Batch sends need list + drafts approved; individual sensitive replies need exact text approved. Nothing in pipeline/loop docs authorises sending by itself. |
| **Credentials & accounts** | Creating accounts, generating/storing passwords (vault only, never chat/board/repo), granting agent access to Mac/repo/email/LinkedIn, API keys, Tailscale/Serve exposure changes, password resets. Agents never ask Jaydeane to paste a password in chat. |
| **Legal & commitments** | Signing anything, pilot agreement changes, pricing/discounts/dates promised to a buyer, exclusivity, data-sharing/anonymisation permissions, IP/trademark filings, ABN/structure changes, insurance decisions. |
| **Data & privacy** | Loading real site/customer data anywhere new, sharing data with a new tool/agent, deleting data (including Secure Folder / pilot data return-or-delete), changing retention. |
| **Scope** | Building any P2 item, adding an agent/tool, pivoting use case/pricing/ICP, pausing buyer calls for product work >1 iteration. |
| **Safety / reputation** | LinkedIn/platform warning or restriction (stop immediately, human pace only), buyer complaint, security incident, leaked secret, wrong-person email sent, claim found to be overstated. |

**Escalation format (Bianca → Jaydeane, one packet):** What / Why now / Options (≤3) / Recommendation / Exact text or amount to approve / Deadline / Default if no reply (= do nothing). Urgent (security, wrong send, platform restriction): flag immediately, contain first (stop sends, rotate secret, draft correction), report what was and was not changed.

**"Stop" means stop now**, then confirm what was/wasn't done. No agent argues with a stop or finishes "one last thing" externally.

**Pre-approved (no escalation needed):** reading repo/docs, drafting (not sending), scoring/deduping lists, running tests, updating task board/dashboard/retro, internal research, preparing approval packets. If unsure whether something is pre-approved, it isn't.

---

## (e) Metrics dashboard

One page, updated by Bianca weekly (daily during pilot shadow run). Lives at `docs/agent-team/DASHBOARD.md`, mirrored to Agent Team folder. Numbers only from evidence — no estimated traction. Targets from pipeline + pilot docs; review 1 Jan 2027, then weekly.

### E1. Buyer pipeline (the numbers that decide)
| Metric | Target / threshold | Source |
|---|---|---|
| Leads deduped + scored | 119/119 before batch 1 | Tracker |
| Batch 1 sent (approved only) | 20; sends without approval = **0** | Send log |
| Reply rate | ≥15% good; **<10% after follow-up = stop & fix** | Tracker |
| Positive replies / referrals captured | ≥2 / ≥2 this fortnight | Tracker, exact words |
| Buyer calls booked / held | ≥3 booked for Jan; 20 held total (Travis) at 4–5/week in Jan | Call log |
| Qualified (pain + owner + budget) | 5 of 20 | Call log |
| Pilot conversations / paid pilots signed | 3 / **1 by end Feb 2027** | Board + signed agreement |
| Declines logged with verbatim reason | 100% | Tracker |

### E2. Commercial-readiness (P0 burn-down)
| Metric | Target |
|---|---|
| P0 criteria verified / total (section a IDs) | 100% before "commercial-ready" declared; show count weekly, e.g. 12/31 |
| Open security/legal blockers | Named list; zero unnamed |
| Demo status | Synthetic-labelled → real anonymised case (binary, with permission evidence) |
| Backup restore last tested | Date; stale >30 days during pilot = red |

### E3. Pilot health (once a pilot is live; blank until then — never backfill)
| Metric | Target |
|---|---|
| Shadow-run accuracy: % days within ±10% of client figure | ≥80% |
| Worst miss + cause | Logged every time |
| Client effort | <15 min/day |
| Decisions faster/different (client-named) | ≥1 by week 4 |
| Support response time | Same business day |

### E4. Loop health (is the agent team helping or theatre?)
| Metric | Healthy sign |
|---|---|
| Tasks claimed → verified per iteration | ≤3 in progress; evidence attached 100% |
| Gate failures by type (code/UI/security/honesty/buyer) | Falling; repeats trigger checklist |
| Jaydeane hours on AtlasIQ admin | ≤ ~30–45 min/day; approval packets ≤3/week |
| Agent output with no buyer/P0 link | **0** — anything else is cut at retro |
| Escalations: raised / answered / defaulted | Defaults = nothing sent/spent, by design |
| Tuition guardrail | $2,600/pay set aside on 23 Dec, 6 Jan, 20 Jan, 3 Feb, 17 Feb — AtlasIQ spend never touches it |

### E5. Dashboard format (weekly, one screen)
```
AtlasIQ — week of <date> AWST
P0 verified: X/Y   Buyer calls: held H/20, booked B   Pilots: conversations C, signed S
Reply rate: R%     Qualified: Q/5                   Demo: synthetic-labelled / real case
This iteration goal: <one line>   Result: <evidence link>
Blocked/escalated: <named, owner, since when>
Retro rule change: <one, or "none">
Next iteration: <goal + max 3 tasks>   Jaydeane decisions needed: <packets>
```

Red flags that force a retro discussion regardless of schedule: reply rate <10%, two iterations no buyer conversation, any honesty/security gate failure, Jaydeane admin time blowing out, tuition set-aside missed, platform restriction warning.

---

## First iteration under this loop (proposed, Jaydeane approves)

1. **Verify:** OpenCode repo audit lands (`atlasiq-repo-audit.md`) → Bianca/Antigravity verify unknowns (stack, deploy, data entry, calc docs, tests, secrets, site claims) → P0 baseline count on dashboard.
2. **Buyer:** Dedupe 119 vs ~201, score top 20, first 5 drafts → approval packet to Jaydeane. Bloom reply decision (Thomas Lenette + Brandon, chat after 18 Jan) in same packet, separate decision line.
3. **Trust:** Claims audit of atlasiqco.com + one-pager against honesty gate; runway calculation doc drafted.

No sends, no spend, no new accounts in iteration 1 without Jaydeane's explicit approval per section (d).

*Loop rules version 1 — 18 Dec 2026. Changes only via retro (section B4) or Jaydeane instruction, dated with reason.*

---

## Repo/UI audit (full)

# AtlasIQ — Repo / UI Audit (Task 2)

**Date:** 18 December 2026 (AWST)
**Repo:** github.com/pmoj1/atlasiq-corridor-lifeline (public, main)
**Head inspected:** `cae0cb45be8abe61ea9d140fd871583ae1f0584e` — "docs: add Agent Team pilot-readiness pack", 2026-12-18T13:46:32Z (via `list_commits`)
**Method:** GitHub connector read tools only (`get_file_contents`, `list_commits`, `search_code`). No writes to GitHub.
**Local clone:** `~/workspace/atlasiq-repo` exists but is **empty** — only `.git`, remote set to the repo, branch `master`, no commits/checkout. Nothing could be inspected or run locally. A real clone is still needed before any code work.
**Caveats:** `search_code` returned `incomplete_results: true` with 0 items for every query (synthetic / runway / csv upload / TODO), so code-search conclusions below rest on direct file reads, not search. Live deployment and atlasiqco.com were **not** checked (no browser in this task) — marked unknown where relevant. Security statements sourced from the repo's own audit doc are labelled as such, not independently verified.

---

## 1. Stack (verified from files)

- **Backend:** Python (3.10+ per Makefile; 3.12 in Docker/CI). Two serving paths coexist:
  - Stdlib `ThreadingHTTPServer` app: `corridor_lifeline/mining_server.py` (35 KB, "Isolated mining demo service") and `cloud_server.py` (single-instance cloud runtime, drops UID/GID to 10001).
  - FastAPI 0.166 + uvicorn + pydantic pinned in `requirements-platform.lock` (typed API layer, `api_v1.py` 32 KB, OpenAPI contract checked in CI via `scripts/export_openapi.py --check`).
- **Frontend:** Vanilla HTML/CSS/JS, no framework/build step for the main app. `dashboard_assets/mining.html` (43 KB), `mining.js` (65 KB), `mining.css` (82 KB), plus ~45 other asset files. Self-hosted MapLibre (per `docs/ui-direction.md`). React/TypeScript is an explicitly **unimplemented** target.
- **Database:** SQLite. Core tables (`mining_schema.py`): `assessments`, `approvals`, `investigations`, `domain_records` (has `tenant_id`), `domain_audit`, `mining_jobs`, `mining_job_events` — mostly JSON `payload TEXT` blobs, positional INSERTs, schema gate is read-only compatibility check, **not a migration framework** (docstring says so).
- **AI:** Optional OpenAI (`OPENAI_API_KEY`/`OPENAI_MODEL` env; local macOS credential file at `~/Library/Application Support/AtlasIQ/ai.json`, 0600, in `mining_credentials.py`). Cloud auto-AI off by default, daily attempt cap 8 (render.yaml).
- **Tests/CI:** ~80 files in `tests/` (Python `unittest` + Node frontend tests). `.github/workflows/atlas-demo.yml` runs on push/PR: unittest discover, compileall, `node --check` on key JS, frontend tests, claude-office npm test/build, OpenAPI drift check, offline demo regression. A second workflow builds macOS releases. Lint = compile + syntax check only; no coverage gate, formatter, or type checker seen.
- **Deploy:** Docker. `deploy/render/` (Render, Singapore region, single instance 0.5 CPU/512 MB, 1 GB persistent disk at `/var/data`, health check `/api/health`, `autoDeployTrigger: "off"`) and `deploy/mining-demo/` (compose, hardened: read-only FS, cap_drop ALL, no-new-privileges, mem/pids limits, localhost-only port). README links a deployed demo at `atlasiq-cloud.onrender.com` — **live status not verified in this audit**.
- **Also in repo:** macOS desktop app (`desktop/`, `macos/`, `.command` launchers), `website/` (incl. a 1.7 MB zip), `integrations/claude-office`, `agents/`, `artifacts/`, `creative/`, `brag-output/`, `business-brand-kit/`, `research/`, `fixtures/` (2022/2024), `Australian Mining Showcase/`, `before meeeting/` [sic].

## 2. Structure / scope assessment

This is no longer a focused fuel-runway prototype — it is a sprawling monolith:

- `corridor_lifeline/` has ~60 Python modules. The pilot-relevant core (`mining.py` fuel planning, `engine.py` risk score, `mining_server.py`, `pilot.py`) sits alongside `chief_of_staff.py` (57 KB), `chief_ai.py`, `workflow_engine.py` (32 KB), `mining_live_agents.py` (40 KB), `hazard_intelligence.py`, `global_intelligence.py`, `news_intelligence.py`, office state, satellite, rail notices, historical replays, etc.
- Root is dominated by generated compliance/traceability docs: `ATLASIQ_BACKEND_REQUIREMENTS_TRACEABILITY.md` (**2.65 MB**), `ATLASIQ_REQUIREMENTS_TRACEABILITY.md` (**1.55 MB**), `FILE-MANIFEST.json` (148 KB), `BUILD_HISTORY.md` (45 KB), plus ~15 other `ATLASIQ_*.md` reports. `docs/` has ~50 more files including 148 KB and 67 KB "Master" prompt docs.
- **Commercial read:** the breadth will impress nobody on a buyer call and actively hurts — every extra surface (agents, office, workflows, Sissingué replay, rerouting demo) is something a pilot user can get lost in, and something that can break. The repo's own docs are honest about this ("single-workspace demonstration… Customer production readiness is not claimed" — README), which is good, but honesty in docs doesn't fix a confusing product surface.

## 3. UI quality / commercial gaps

Verified from `mining.html` headings/nav: Command centre, Incident queue, Operational exposure map, Investigation workspace, Source intelligence, Evidence register, Mining operations & dependencies, Asset register, Fuel continuity model, Contingency decisions, Executive briefing, Agent activity, Workflow Studio, plus separate pages (operations, context, locations, weather, evidence-replays, sissingue-replay, reroute-demo, earth, road, office).

- **The hero product is buried.** The pilot offer leads with "hours of fuel left before reserve". The word **"runway" does not appear at all** in `mining.py` or `mining_domain.py` (keyword count 0); the UI calls it "Fuel continuity model" inside a "Continuity" destination, one of ~8 top-level nav areas. A fuel manager landing here sees a command centre / incident queue / map first — not their runway number.
- **Risk score:** `engine.py` is a transparent heuristic (rainfall points 0/10/25/40, BOM warning points 10/30, rail status), docstring: "Versioned heuristic, not a probability or a calibrated closure forecast." Explainable — good — but weights are uncalibrated and must be presented that way.
- **Glass/ops-console aesthetic** (atlas-glass.css, atlas-operations.css 27 KB, mining.css 82 KB): three overlapping CSS systems suggest visual drift; actual rendered quality, responsiveness, and accessibility are **unknown** (not viewed live). 82 KB hand-written CSS + 65 KB single JS file = high regression risk on any UI edit; no component structure.
- Synthetic-data labelling exists in docs and reportedly in UI ("visible live/synthetic boundaries" per ui-direction.md) — **not verified visually**.
- Unknowns: mobile/tablet behaviour (site users are often on tablets/phones), empty/error/loading states quality, "last updated" timestamps on numbers, keyboard/screen-reader accessibility, page load on 512 MB Render instance with 65 KB JS + 255 KB GeoJSON.

## 4. Auth / tenancy

- **One shared workspace access token** (`ATLASIQ_ACCESS_TOKEN`, generated by Render), session cookie, 8-hour expiry, memory-only sessions. Repo's own `ATLASIQ_SECURITY_AUDIT.md` (10 Dec 2026) verdict: *"protected single-workspace development prototype; not approved for customer data or production"* and flags identity/tenant authorization as the P1 pilot release gate: "one shared demonstration login secret, not an OIDC/OAuth user system" (truncated in read, substance clear).
- `domain_records`/`domain_audit` carry `tenant_id`, so a tenancy seam exists in data, but there is **no per-user account, role, or proven tenant isolation** in what was read. Two pilot customers cannot safely share this deployment today.
- Positives (per repo audit doc, not independently verified): Host/Origin/CSRF checks on mutations, constant-time secret comparison, Secure/HttpOnly/SameSite=Strict cookies, CSP + asset allowlists, parameterised SQL, path-traversal rejection, 182/182 tests + 12/12 probes at that baseline. `.gitignore` correctly excludes `.env*` (except example), `output/`, `dist/`. Secrets via env/hosting secret manager; `.env.example` contains placeholders only.
- **Unknown:** whether secret scanning is enabled on the public repo, whether git history contains any leaked key, backup/restore of the Render disk, uptime monitoring/alerting. Public repo + customer data later = history must be scanned before pilot (run_secret_scanning exists but is a write-class tool; not run — no writes authorised).

## 5. Data ingestion (synthetic vs real)

- README is explicit: real external evidence (weather/warnings etc.) is kept separate from **explicitly synthetic mine, inventory, suppliers and financial assumptions**. `mining.py`: "Deterministic mine fuel planning. Synthetic examples are not predictions." Seed path: `make seed-demo` → `mining_admin seed` → `output/mining/mining.sqlite3`.
- **No customer data ingestion exists.** No CSV/upload code found in `mining.py`, `mining_domain.py`, `pilot.py`, `mining_server.py` (keyword counts 0); security audit confirms: "Upload/document ingestion is absent." Inputs today are manual scenario fields in the UI (e.g. `quantity_l`, `consumption_lph`, delivery hours) and config JSON (`config/locations.json`, `live.json`, `road-watch-port-hedland.json`).
- No export (CSV download of customer data) found. Audit trail partially exists (`domain_audit`, approvals, saved assessments & audit history UI) but is assessment-centric, not "who changed tank level when".
- This is the single biggest pilot gap: the pilot offer promises "we load your real numbers" in week 1 — today that means hand-editing scenario inputs / seed data, with no validation story for real site data, no import template, no stale-data handling.

## 6. Deployment / ops

- Render Singapore, single instance, auto-deploy **off** (deploys are manual — good for control, bad if forgotten), 1 GB disk, SQLite on that disk. **Unknown:** backups, restore test, uptime, whether the deployed build matches head, TLS (Render-provided, presumed), log retention, error alerting to Jaydeane's phone.
- **Data residency:** Singapore region. WA mining customers may ask; an AU region story (or a clear answer) is needed before a pilot agreement. Unknown whether Render AU region is available on this plan — verify, don't assume.
- 512 MB / 0.5 CPU with AI investigations + map + monitors: performance under pilot load unknown. `ATLASIQ_CLOUD_AUTO_AI=false` and daily cap 8 keep OpenAI spend bounded — good.
- Makefile hardcodes Codex runtime paths (`~/.cache/codex-runtimes/...`, `~/.codex/runtime-envs/...`) with fallbacks — works on Jaydeane's Mac, friction for anyone else. `make dev` runs mining_server on :8780 with monitor.

## 7. Docs

- Volume is enormous and largely machine-generated compliance artefacts; the useful human docs (README, demo-walkthrough, ui-direction, security audit, remediation plans) are drowned. README itself is long and demo-feature-led (Sissingué value case with −US$52k/US$149k/US$398k modelled figures is the first section — assumption-based and labelled as such, but a buyer skimming will read it as the product).
- Website copy in repo (`website/corridor-lifeline-copy.md`, Oct 2026) is an unpublished draft, honestly framed ("Early prototype · Solo founder"). **What atlasiqco.com currently claims is unknown** — must be checked before outreach drives traffic there.
- No LICENSE file seen at root (unknown — not in root listing). No CONTRIBUTING/SECURITY.md seen. Ownership/IP for pilot agreement: unknown.

---

## Prioritised gaps

### P0 — before a pilot customer touches it

1. **Per-user auth + tenant isolation.** Replace shared token with real accounts (even simple email+password via a proven library/provider, or magic links), pilot users see only their site. Test isolation by URL tampering. (Repo security audit agrees.)
2. **Customer data ingestion.** Manual entry form + CSV upload for the minimum dataset (tank capacity, current level, burn rate, reserve, deliveries) with validation and plain-English errors; CSV template download; audit trail of who/when; CSV export of their data. Currently: none of this exists.
3. **Pilot-mode UI (see §8).** Runway-first single screen; hide agents/office/workflows/replays from pilot users. Rename "Fuel continuity model" → fuel runway language buyers use.
4. **Backups + restore test** for the SQLite disk; uptime/error alerting. Currently unknown — assume absent until proven.
5. **Secret-scan git history** (public repo) and enable GitHub secret scanning; rotate anything found. Unknown status today.
6. **Data-residency answer** (Singapore vs AU) and privacy policy/terms/pilot agreement live; check atlasiqco.com claims for over-claiming. (Legal items tracked in commercial-readiness doc.)
7. **Finish the local clone** (`~/workspace/atlasiq-repo` is empty) and verify the deployed Render build matches head; record deployed URL/version somewhere durable.

### P1 — during first pilots

8. Threshold alerts (email/SMS when runway < X hours) — the "2am feature"; `alerts.py` exists but pilot-grade delivery unknown.
9. Delivery-slip what-if in the runway view ("tanker +12h → runway Y").
10. Weekly sponsor summary (PDF/email) generated from real pilot data.
11. Roles (viewer/editor/admin), data-entry reminders when today's reading is missing.
12. Repo hygiene: move generated traceability/manifest docs out of root (or to a `docs/generated/`), delete/zip-archive dead dirs (`before meeeting`, brag-output, website zip), add LICENSE + SECURITY.md, rename nothing load-bearing mid-pilot.
13. Consolidate CSS (three systems) and split `mining.js`; add a formatter/linter + coverage reporting in CI. Do this only behind the pilot-mode UI, not as a rewrite.
14. Accessibility + tablet pass on the pilot screens; verify synthetic/real labelling is unmissable.

### P2 — explicitly later

15. React/TypeScript rewrite, telemetry/SAP/fuel-card integrations, ML forecasting, SSO/SAML, SOC 2, multi-region, mobile app, self-serve billing. All correctly deferred in existing docs — keep them deferred; the workflow/agent/office surfaces should be frozen, not extended, until a paid pilot exists.

## 8. Specific UI/product fixes (pilot-shaped)

1. **Pilot home = runway hero.** One screen: giant "37 hrs to reserve" (with date/time it hits reserve), tank level vs capacity bar with reserve line, burn rate, next confirmed delivery, corridor status strip, "last updated HH:MM AWST" + stale-data banner if >24h old. Risk score demoted to a small supporting chip with "how this is calculated" expandable showing the rain/warning/rail points.
2. **Assumptions always visible** next to outputs (capacity, current level + when measured, burn L/hr + source, reserve threshold) — editable inline by authorised users, changes audit-logged.
3. **Scenario bar:** one-tap what-ifs — delivery +12h/+24h, road closed 48h, burn +20% — each recomputing runway and showing decision deadline ("order by Tue 14:00 to stay above reserve").
4. **Data entry that takes <15 min/day:** single form (today's level, burn, deliveries) + CSV upload with template and row-level error messages; success confirmation showing the new runway immediately.
5. **Nav for pilot users: Runway · Deliveries · Scenarios · History · Settings.** Everything else (agents, workflows, office, replays, executive, investigations) hidden behind an admin/founder flag — not deleted, just not in the customer's face.
6. **Trust furniture:** synthetic/demo badge on demo data, real-data badge on pilot data, source + timestamp on every external signal (BOM warning, road status), "not a closure forecast" line under the score, export-my-data button, support email in footer.
7. **Empty/error states** written for a fuel manager, not a developer ("No tank reading yet today — add one to update runway"), and a demo reset that restores the labelled synthetic case cleanly for sales calls.
8. **Demo script alignment:** default demo landing should be the runway screen with one realistic (ideally real anonymised) WA corridor case — not the command centre map. Sissingué/rerouting become appendix material, not the opener.

## Unknowns register (do not guess)

Live deployment status/version/uptime · atlasiqco.com current claims · backups/restore · secret-scanning status & history cleanliness · rendered UI quality/responsiveness/accessibility · performance on Render 512 MB · LICENSE/IP status · ABN/structure/insurance (in readiness doc) · whether `alerts.py` can deliver email/SMS today · OpenAI spend/licensing terms for customer-facing use · external feed licences (BOM etc.) for commercial use.
