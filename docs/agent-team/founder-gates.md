# Founder gates register — remaining Jaydeane-only decisions before pilots

**Prepared:** 19 December 2026 (AWST) by OpenCode for A17.
**Refreshed:** 21 December 2026 (AWST) by OpenCode for A198; **A220 consolidated update** 21 December 2026 (AWST) at `origin/main` `58dff6e` (assignment head `75bc751` or later) — deployment path Fly.io setup approved 21 Dec morning (per A220 assignment evidence), buyer outreach paused since 2026-12-21 02:08 AWST, docs-only, no gate actioned/cleared/waived.
**Scope:** one consolidated list of every remaining blocker in the repository evidence
that only **Jaydeane (founder)** can clear before AtlasIQ can run a real pilot or
onboard real customer data. This is a decision register, not an approval, a legal
opinion or a production-readiness certificate.

**Evidence boundary:** compiled from repository documents on `main` as observed
during A17, then refreshed by A198 at base `610b31a` (see the **A198 refresh**
section below, which supersedes stale A17 preparation-time status text where dates
differ). Neither A17 nor A198 performed any deployment, DNS/TLS probe, secret access, spend,
sign-up, provider call, mailbox/account check or buyer contact. Dated observations
from earlier lanes are cited as dated observations; where current live state was
not verified, this register says **unknown** rather than guessing. A repository
bundle, local test pass or synthetic drill does not prove production state.

**Hard rule:** until the relevant gates below are recorded as cleared by Jaydeane,
AtlasIQ remains a **solo-built working prototype with synthetic demo data, no
customers, pilots or revenue**, and no buyer sending, deployment, DNS change,
secret entry, spend, sign-up, provider commitment, real customer data or external
claim beyond that baseline is authorised.

## Status summary

| Gate | Blocker | Current status (evidence as recorded) |
|---|---|---|
| G01 | Buyer list + exact drafts approval before any sending | **BLOCKED — PAUSED since 2026-12-21 02:08 AWST — NOT APPROVED — NOT SENT — do not resume.** Buyer packet readiness is preparation-only (0 repo candidate rows); exact recipient rows/drafts and written approval remain Jaydeane-only. |
| G02 | Production deployment approval + `ATLASIQ_PILOT_ONLY=true` on the real host | **FLY.IO SETUP APPROVED 21 Dec morning (assignment evidence); PRODUCTION DEPLOYMENT NOT EXECUTED/VERIFIED BY AGENTS.** Approved setup path only; live deployed commit, `ATLASIQ_PILOT_ONLY=true` state, host config and rollback revision remain **unknown/unverified**; no agent deployment performed. |
| G03 | DNS/TLS and approved public HTTPS origin | **OPEN / UNKNOWN CURRENT STATE; FLY.IO SETUP APPROVED, PUBLIC ORIGIN NOT CONFIRMED.** No DNS/TLS probe/change by A220; 18 Dec apex/www observations remain last recorded; exact Fly.io public hostname/origin and DNS/TLS records need Jaydeane confirmation. |
| G04 | Host secrets and environment configuration | **NOT VERIFIED.** Fly.io setup path approved 21 Dec morning, but no production host secret/env values are entered/verified by agents; values stay only in the approved host secret manager, never repo/chat/logs; Render secret-manager details are historical. |
| G05 | Pricing and commercial terms confirmation | **PROPOSAL ONLY — PRICING DECISION OPEN.** Prices, 50/50 payment, four-week scope and success criteria remain proposals; no signed pilot, revenue or customer; Jaydeane must decide/record final pricing and terms. |
| G06 | Public legal/privacy pages and website claims | **DRAFT / NOT PUBLISHED.** Local draft has `[brackets]` for entity/ABN/contact/hosting; tested policy paths on Netlify target returned 404 on 18 Dec; custom domain unverified; legal review/publication remain Jaydeane-only. |
| G07 | Frontend UI via Codex / UI acceptance | **UNKNOWN / OPEN — CODEX FRONTEND PARKED.** No Codex frontend deliverable or assignment recorded; backend/docs lanes did not touch frontend/UI/styles/templates; existing `/pilot` local QA remains, Safari/WebKit + axe unverified, A2 Codex review absent. |
| G08 | Provider data rights and attribution | **NOT CLEARED.** Open-Meteo, VicEmergency and legacy BOM are blocked; several feeds are Needs review; no approver has signed any row; only permissive vendored notices are recorded as cleared subject to founder sign-off. |
| G09 | Backup destination, encryption/keys, RPO/RTO and restore rehearsal | **LOCAL SYNTHETIC PROOF ONLY — PRODUCTION NOT IMPLEMENTED / UNVERIFIED; FLY.IO SETUP/APPROVAL DOES NOT SUPPLY OFFSITE BACKUP.** Local `pilot_backup` restores a coherent `encrypted:false` set into a new directory and local synthetic proofs pass (A14/A42/A73/A98/A195/A212); no encrypted offsite destination, key custody, schedule, retention job, production restore rehearsal or deletion propagation exists. |
| G10 | Monitoring, alert routing and on-call ownership | **NOT CONFIGURED.** No uptime/error/cost alerts, status page, error tracker or access log; alerts need founder-selected tools/accounts and named owners. |
| G11 | Model/AI spending policy and automatic AI | **DEFAULT OFF / LIVE STATE UNKNOWN.** No paid model key in reviewed checkout; `ATLASIQ_CLOUD_AUTO_AI=false` default; daily attempt cap is not a monetary budget; founder policy decision open. |
| G12 | Retention, deletion, offboarding, processors and residency policy | **NOT RESOLVED.** No automated retention, bulk/tenant/account/backup deletion, audit redaction or tenant-wide revocation; per-user lifecycle reset/disable/enable and per-site readings deletion exist and local deletion/audit/re-creation proofs are strong, but prior audit snapshots/auth/backups remain and policy/legal decisions stay open. |
| G13 | Support contact and escalation expectations | **NOT PROVIDED.** Support contact/escalation placeholders remain unfilled; cannot be invented in customer-facing material. |
| G14 | Disk headroom, capacity and hosting budget owner | **OPEN — FLY.IO RESOURCE/BUDGET DETAILS NOT VERIFIED.** Historical Render 1 GB/0.5c-512mb plan is dated; Fly.io setup approved 21 Dec morning but Fly.io budget/resource/volume/headroom thresholds, alerts, hosted soak and resize authority remain unconfirmed/Jaydeane-only. |
| G15 | Qualified pilot site, founder-led discovery and data permissions | **NOT ESTABLISHED — OUTREACH PAUSED.** No qualified pilot, interested buyer or reachable contact is recorded; no real customer/data permission exists; demo is synthetic; buyer outreach paused since 2026-12-21 02:08 AWST — do not resume. |
| G16 | Final security acceptance and residual-risk sign-off | **OPEN / UNKNOWN.** Bounded local tests/reviews through current evidence exist (including audit immutability, deletion, delivery, backup, API-contract maps), but independent security acceptance, A2 Codex review, production state verification and founder residual-risk sign-off remain open; no gate cleared/waived by A220. |

## A220 consolidated Jaydeane-only founder-gates list (21 December 2026)

**Prepared:** 21 December 2026 (AWST) by OpenCode for A220 (BACKEND/DOCS ONLY;
this existing register only + required `AGENT-COMMS.md` DONE entry + own
`TASK-BOARD.md` row 220; frontend/UI/styles/templates parked for Codex and
untouched). **Verified evidence base:** `origin/main` claim `58dff6e` (pulled
after assignment head `75bc751`; current board/comms through A215/A220 claims;
code/test tree unchanged since `00b1667`; Tendai baseline suite **1021 tests
OK, skipped=1 at `00b1667`** — A220 docs-only ran **no test suite**). A220
performed no deployment, DNS/TLS probe/change, secret access/change, spend,
sign-up, provider call, mailbox/account action, email sending or buyer contact.
**No gate is actioned, cleared or waived by A220; every gate remains
Jaydeane-only and the verdict is NOT YET READY FOR PILOTS.**

**Single current Jaydeane-only blocker list — what is already approved vs what
is still Jaydeane's to do (one exact action per gate):**

| Gate | What is already approved / current known state | Still Jaydeane-only — exact one action |
|---|---|---|
| **G01 Buyer list + exact drafts / buyer outreach** | **Nothing approved or sent.** Buyer packet readiness is preparation-only (0 candidate rows populated from repo evidence; drafts NOT APPROVED — NOT SENT); **buyer outreach is paused since 2026-12-21 02:08 AWST** and must not be resumed by agents. | Keep outreach paused; only if you choose to resume, personally review and approve the exact recipient rows and exact first-five draft texts in the private vault and record a dated written approval/unpause. |
| **G02 Deployment + `ATLASIQ_PILOT_ONLY=true`** | **Fly.io setup is approved (Jaydeane, 21 December 2026 morning — A220 assignment evidence).** That approves the Fly.io setup path only; no production deployment, hosted commit/flag verification, operator access or live pilot route check was executed or verified by agents; last documented legacy app deploy is historical. | Complete or direct the production Fly.io deployment for a named reviewed commit with **`ATLASIQ_PILOT_ONLY=true`**, and record the approved change window and rollback revision. |
| **G03 DNS/TLS + public HTTPS origin** | **Fly.io setup path approved, but no public origin/DNS/TLS state is confirmed or changed by agents.** 18 Dec observations (apex TLS failure, `www` hostname mismatch, Netlify target responding) remain the last recorded checks; current live state is unknown. | Confirm the exact approved Fly.io public HTTPS origin, DNS and TLS records (or explicitly accept the Fly provider hostname), and complete/authorise those records yourself. |
| **G04 Host secrets + environment** | **Fly.io setup is approved, but no production host secret/environment values are entered or verified by agents.** `ATLASIQ_PILOT_ONLY` blueprint default is `false`; `ATLASIQ_CLOUD_AUTO_AI=false`; no secret values in repo/chat/logs; earlier Render secret-manager details are historical. | Enter and verify the required production Fly.io environment/secrets directly in the approved host secret manager (including `ATLASIQ_PILOT_ONLY=true`, approved public origin, persistent data/volume config, and any token/AI key only if separately approved) while keeping values out of repo/chat/logs. |
| **G05 Pricing + commercial terms** | **PROPOSAL ONLY — no price/offer/terms are approved.** AUD 2,950 founder / AUD 4,950 standard pilot and 50/50/four-week/success criteria remain proposals; no signed pilot, customer, revenue, entity/ABN/tax/contract/liability/legal review is confirmed. | Decide and record the final pilot price(s), discount/conditions, contracting entity/tax/payment/liability position and approved external offer wording. |
| **G06 Legal/privacy pages + public claims** | **DRAFT / NOT PUBLISHED.** Local draft has `[brackets]` for entity/ABN/contact/hosting; tested Netlify policy paths returned 404 on 18 Dec; legal review/publication not done; no legal advice or policy invented. | Supply the legal entity/ABN/contact/hosting facts, approve lawyer-reviewed terms/privacy and honest public claims wording, and authorise publication on the chosen host. |
| **G07 Codex frontend + final UI acceptance** | **CODEX FRONTEND PARKED — no deliverable, assignment or acceptance recorded.** Existing `/pilot` portal has local Chromium QA and bounded review, but Safari/WebKit and axe/accessibility checks are unverified and the separate A2 Codex security review/report is absent; A220 did not touch frontend/UI/styles/templates. | Decide and record whether Codex will build/redesign/review the frontend or whether the existing `/pilot` portal is accepted for the pilot (with required Safari/axe/A2 reviews); if Codex is to act, prompt and scope it yourself. |
| **G08 Provider data rights + attribution** | **NOT CLEARED.** Open-Meteo, VicEmergency and legacy BOM are blocked; several feeds need review; no provider terms/licences/rights are signed or purchased; only permissive vendored notices are recorded subject to founder sign-off. | For every provider row decide approve with terms version/date, attribution and caching/export conditions, or authorise disabling its fetch/display/export, including any funded commercial licence. |
| **G09 Backup/recovery destination + keys** | **LOCAL SYNTHETIC PROOFS ONLY.** Local `pilot_backup` coherent `encrypted:false` helper and synthetic proofs exist (A14/A42/A73/A98/A195/A212 evidence); no automated schedule, encrypted offsite copy, key custody, retention/expiry job, production restore rehearsal or deletion propagation exists; Fly.io setup approval does not supply these. | Choose and authorise the encrypted offsite backup destination/region, key custody/custodians, Fly.io execution path with writer quiescing, schedule/retention/RPO/RTO and an isolated production-like restore rehearsal. |
| **G10 Monitoring + alert routing + on-call** | **NOT CONFIGURED.** No uptime/error/cost alerts, status page, error tracker or application access log; no named on-call/security owner; alerts require founder-selected tools/accounts and spend. | Choose and authorise the monitoring/error/alert tools and accounts/spend (or explicitly accept manual-only monitoring), alert recipients/thresholds, and name primary/backup on-call and security incident owners. |
| **G11 Model/AI spending + automatic AI** | **DEFAULT OFF / LIVE STATE UNKNOWN.** No paid model key in reviewed checkout; `ATLASIQ_CLOUD_AUTO_AI=false` default; daily attempt cap is not a monetary budget; OpenAI terms/retention/processing position unrecorded. | Decide and record whether paid AI/model use stays off for the pilot or is approved with a real account-level usage/budget limit, agreed provider terms/retention/residency position, permitted features and customer-data policy. |
| **G12 Retention + deletion + offboarding + residency + processors** | **NOT RESOLVED.** Only per-user A43 reset/disable/enable and per-site readings deletion exist; local deletion/audit/re-creation proofs are strong but no automated retention job, bulk/tenant/account deletion or closure, tenant-wide force-logout, audit purge/redaction, backup erasure/destruction, encryption-at-rest, processor/residency/legal policy is approved; prior audit snapshots/auth/backups remain by documented design. | Approve the written retention/redaction periods per data class, tenant/account closure and backup-deletion exceptions, processor/residency terms and lawyer-reviewed customer privacy/terms wording, then authorise any resulting tooling or one-off procedure. |
| **G13 Support contact + escalation** | **NOT PROVIDED.** Support contact/escalation placeholders remain unfilled; no pilot customer exists; contact details cannot be invented. | Provide the monitored support channel/escalation route, sustainable support hours/response expectation and approved public wording, and authorise any alias/website update. |
| **G14 Hosting budget + capacity/disk owner** | **FLY.IO SETUP APPROVED, BUT RESOURCE/BUDGET DETAILS UNCONFIRMED.** Earlier Render 1 GB / 0.5c-512mb plan is historical; no Fly.io plan cost, volume/disk headroom, resize thresholds, alert owner or hosted load/soak evidence is documented in repo. | Confirm and approve the Fly.io production resource/budget/volume/disk-headroom limits, resize triggers and emergency spend authority, alert/on-call owner, and whether any hosted load/soak test is funded. |
| **G15 Qualified pilot site + data permission** | **NOT ESTABLISHED — outreach paused since 2026-12-21 02:08 AWST.** No qualified pilot, interested buyer, reachable contact, signed agreement or real customer/data permission exists; demo is synthetic only. | Only after G01 is explicitly unpaused/approved, personally lead and qualify a specific pilot site/corridor and obtain written data permission, agreement scope and privacy/retention terms before any real customer data is entered. |
| **G16 Final security acceptance + residual-risk sign-off** | **OPEN / UNKNOWN.** Local synthetic tests/evidence maps/reviews through current board/comms exist (including audit immutability, deletion, ingestion/runway, auth/tenancy, backup and API-contract evidence), but independent production security acceptance, A2 Codex report, live host/TLS/flag/secret verification and founded residual-risk acceptance are absent; no gate actioned/cleared/waived by A220. | Decide whether the absent A2 Codex review or any other independent review is required, review the final evidence set and record a dated written residual-risk acceptance (scope, conditions, approver). |

**Current evidence-consolidation note:** later backend/docs lanes through current
board/comms (A182-A215 evidence maps/reviews including A204 CLI/load harness,
A205 buyer-packet preparation readiness, A206 auth/tenancy, A207 ingestion/runway,
A212 backup/onboarding, A215 API contract map and A196/A198/A220 gate/founder
documents) strengthen local synthetic evidence and documentation but **close no
Jaydeane-only founder gate**. Historical A17/A198 detail sections below are
retained for provenance; where they mention Render-only deployment/secret/disk
details, this A220 consolidated list supersedes them with the Fly.io setup
approval recorded above and still-unexecuted/unverified production actions.
Buyer outreach remains **paused since 2026-12-21 02:08 AWST and must not be
resumed**; all gates remain open and **NOT YET READY FOR PILOTS** remains the
verdict.

## A198 refresh — 21 December 2026 (AWST), evidence base `610b31a`

**Prepared:** 21 December 2026 (AWST) by OpenCode for A198 (founder-gates refresh;
docs-only; this file plus required comms/board row only; frontend/UI/styles/
templates untouched; no gate actioned by any agent). **Verified base:**
`origin/main` `610b31a` (A188-A190, A192 and A193 recorded Done and verified;
full Python suite recorded 1017 tests OK, skipped=1; A191 was claimed on row 192
and running in another session at assignment and is not counted or touched here).
A198 performed **no** deployment, DNS/TLS probe, secret access/change, spend,
sign-up, provider call, mailbox/account action, buyer contact, email sending or
real-customer-data change. Repository/local synthetic evidence does not prove
production/deployment/DNS/secrets state; live production state remains
**unknown/unverified**.

**Current verdict: NOT YET READY FOR PILOTS.** All Jaydeane-only founder gates
G01-G16 remain **OPEN / NOT CLEARED**; backend proof lanes do not replace founder
approval. **Buyer outreach is HARD PAUSED:** Jaydeane stopped/paused outreach
sending on **2026-12-21 02:08 AWST**. Do not resume sending, follow up, contact
any buyer or create new outreach until Jaydeane gives explicit written direction
to resume and approves the exact list/drafts (G01). G01 remains **BLOCKED —
PAUSED — NOT APPROVED — NOT SENT**.

**What A182-A193 lanes since A17 recorded/closed (backend/evidence lanes only;
none clears a founder gate):** A182 independent evidence-citation review of
A175-A178; A183 pilot CLI audit-export/export flags honesty proof; A184 pilot CLI
readings-deletion flags honesty proof; A185 post-A175 CI observation; A186
delivery-bearing tenant data-deletion cascade honesty proof; A187 independent
review of A179-A181 DONE evidence; A188 CI observation after `0a704ce`; A189
pilot CLI sites-deletion flags honesty proof; A190 pilot audit-log immutability
proof (read-only copy, copied/exported audit never mutates source); A192
evidence-only delivery-deletion honest finding (no standalone delivery record or
delivery-delete API exists; only per-site readings deletion); A193 corridor
reopening runway-recovery honesty proof. These strengthen local synthetic
regression evidence for deletion/audit/CLI/CI/runway behavior but **close no
Jaydeane-only gate**: deployment/DNS/TLS/host secrets, pricing decision, Codex
frontend, buyer outreach, provider rights, backup destination/encryption/keys/
RPO-RTO/production restore, monitoring/on-call, AI spending policy, retention/
offboarding/legal policy, support contact, hosting budget, qualified pilot/data
permission and final residual-risk sign-off all remain open/unknown. A195/A196/
A197/A198 concurrent lanes are outside this `610b31a` evidence snapshot and are
not counted here; A191 row 192 is active and untouched.

### Exact Jaydeane-only action required per gate (one action each)

- **G01 — Buyer list + drafts (PAUSED):** Keep outreach sending paused and do not
  authorise any contact unless you personally review and approve the exact
  recipient rows and exact draft texts in the private vault and record a dated
  written approval/unpause.
- **G02 — Production deployment:** Give written approval naming the exact
  reviewed commit/tree, change window, operator and pilot scope for a real paid
  Render deployment with `ATLASIQ_PILOT_ONLY=true`, including the rollback
  revision/rule.
- **G03 — DNS/TLS origin:** Choose the approved public HTTPS origin (provider
  hostname or a specific custom hostname), and if custom, verify/attest DNS and
  certificate control and approve the exact DNS/TLS records yourself.
- **G04 — Host secrets/env:** Enter and confirm the production Render environment
  and secret values directly in Render's secret manager (including
  `ATLASIQ_PILOT_ONLY=true` and the approved `ATLASIQ_PUBLIC_ORIGIN`), keeping
  values out of the repo, chat, logs and agent output.
- **G05 — Pricing decision:** Decide and record the final pilot price(s),
  founder-discount conditions, contracting entity/tax/invoice/liability position
  and approved external offer wording; no price or term is authorised until then.
- **G06 — Legal/privacy pages + claims:** Supply the legal entity/ABN/contact/
  hosting-region facts, approve honest lawyer-reviewed terms/privacy and public
  claims wording, and authorise publication on the chosen host.
- **G07 — Codex frontend:** Decide and record whether Codex will build/redesign/
  review the frontend or whether the existing `/pilot` portal is accepted for
  the pilot (with any required Safari/axe/A2 review); if Codex is to act, prompt
  and scope it yourself.
- **G08 — Provider data rights:** For every provider row decide approve with
  terms version/date, attribution and caching/export conditions or authorise
  disabling its fetch/display/export, including any funded commercial licence.
- **G09 — Backup/recovery:** Choose and authorise the encrypted offsite
  destination/region, client-side encryption/key custody/custodians, Render
  execution path with writer quiescing, schedule/retention/RPO/RTO and an
  isolated production-like restore rehearsal.
- **G10 — Monitoring/on-call:** Choose and authorise the monitoring/alerting/
  error-tracking tools and accounts/spend (or explicitly accept manual-only
  monitoring), alert recipients and thresholds, and name primary/backup on-call
  and security incident owners.
- **G11 — AI/model spending:** Record whether paid AI/model use stays off for
  the pilot or is approved with a real account-level budget/usage limit, agreed
  OpenAI terms/retention/residency position, permitted features and customer-data
  policy.
- **G12 — Retention/offboarding/legal:** Approve the written retention and
  redaction periods per data class, tenant/account deletion or closure policy,
  backup deletion exceptions, processor/residency terms and customer-facing
  privacy/terms wording (with legal review), then authorise any resulting
  tooling or one-off procedure.
- **G13 — Support contact:** Provide the monitored support channel/escalation
  route, sustainable support hours/response expectation and approved public
  wording, and authorise any alias/website update.
- **G14 — Hosting budget/capacity:** Set and approve the monthly hosting/backup/
  monitoring budget, disk usage thresholds and resize trigger/emergency spend
  authority, capacity owner and whether any hosted load/soak test is funded.
- **G15 — Qualified pilot/data permission:** Only after G01 is explicitly
  unpaused/approved, personally lead and qualify a specific pilot site/corridor
  and obtain written data permission, agreement scope and privacy/retention terms
  before any real customer data is entered.
- **G16 — Final residual-risk sign-off:** Decide whether the absent A2 Codex
  review or any other independent review is required, review the final evidence
  set and record a written dated residual-risk acceptance (scope, conditions,
  approver) before real pilot data.

## Gate details

### G01 — Buyer list and exact drafts approval before any sending

- **What it is:** Written founder approval of the **exact** first buyer batch
  before any outreach, reply, follow-up or channel action. The packet is
  preparation only: its candidate table has **0 rows populated from repo
  evidence** because the repo contains only aggregate counts and no lead roster;
  detailed ranking and five organisation-level review drafts remain in the
  private vault. All 20 buyer send/reply fields are blank, verified warmth is 0
  for all 20, contactability/employment/replies/bounces/opt-outs/invitation
  outcomes are unverified, and prior logged email companies plus logged
  invitations were screened only at aggregate level. Account reconciliation of
  actual replies/declines/bounces/invitations was not authorised or performed;
  historical personalised-note capacity was reported exhausted and current limits
  are unknown. Any warm-reply draft already prepared also needs approval before
  sending.
- **Why only Jaydeane:** AGENT-COMMS makes founder approval of the list and
  drafts a hard rule; only Jaydeane controls the private vault, personal
  accounts, suppression/history register and approval record. Agents must not
  contact buyers, invent candidate identities or paste raw campaign/PII records
  into Git.
- **Exact decision/action needed from Jaydeane:**
  1. Review the private-vault top-20 ranked shortlist and five existing
     organisation-level review drafts, and authorise a separately documented
     account reconciliation of actual replies, declines, bounces and invitation
     outcomes if it has not been done.
  2. Confirm a complete private unified suppression/history and cross-channel
     overlap check, current role/contactability, consent/legal basis and
     address-level deduplication for every proposed recipient; choose a
     no-spend channel/cadence plan that respects current limits.
  3. Supply/approve the exact ordered rows and exact first-five draft text (or
     complete the packet privately from verified vault data without copying
     PII into the repo) and sign the approval block in
     [buyer-top20-approval-packet.md](buyer-top20-approval-packet.md) section 6:
     operator, date/window, one channel per recipient, maximum **5** first
     sends, exact draft version/hash, no attachments/deck/CV/score/price/results,
     no automation/bulk upload/purchased upgrades/follow-ups.
  4. Separately approve any reply draft (including the warm mentorship
     scheduling reply) before it is sent.
- **What Bianca/agents do immediately after:** record the approval reference
  privately without copying raw PII into the repo; confirm the preflight,
  operator and window; send only the exact approved messages human-paced; log
  outcomes; keep every other row on HOLD; treat any reply, referral, follow-up,
  later batch, other channel, price/date quote or real-data request as requiring
  separate approval.
- **Current status:** **BLOCKED — PAUSED — NOT APPROVED — NOT SENT.** Jaydeane
  paused outreach sending on 2026-12-21 02:08 AWST; no agent may resume/send/
  follow up or contact buyers without explicit written direction to resume and
  approval of the exact list/drafts. The packet has 0 candidate rows from repo
  evidence; private-vault review, reconciliation, suppression/contactability
  verification and founder approval are pending. No qualified pilot or reachable
  contact has been established.
- **Evidence:** [buyer-top20-approval-packet.md](buyer-top20-approval-packet.md),
  [buyer-top20-readiness.md](buyer-top20-readiness.md),
  [atlasiq-pilot-pipeline.md](atlasiq-pilot-pipeline.md),
  [email-improvement-signals.md](email-improvement-signals.md),
  [AGENT-COMMS.md](AGENT-COMMS.md) protocol and limits,
  [TASK-BOARD.md](TASK-BOARD.md) task 18.

### G02 — Production deployment approval and `ATLASIQ_PILOT_ONLY=true` on the real host

- **What it is:** Explicit approval to deploy a specific reviewed commit/tree to
  the real paid Render service and to run it in pilot-only mode. A paid Render
  service (`atlasiq-cloud`, Singapore, `0.5c-512mb`, one instance, 1 GB disk)
  exists; auto-deploy is off. The blueprint defaults `ATLASIQ_PILOT_ONLY` to
  `false`; the live configured value and behaviour are **unknown and
  unverified**. External unauthenticated checks on 18 Dec observed
  `/api/health` 200 and protected routes 401, but the last documented application
  deployment is 14 Dec 2026 (`13aa631`), and later commits (including the pilot
  routes, A6 gating, A8 hardening, A9/A10) are not proven live. With the flag
  `true`, legacy `/office*`, `/api/mining*`, `/api/v1*`, shared `/api/login` and
  replay surfaces must return the same 404 shape while `/`, `/api/health`, pilot
  assets and `/api/pilot/*` keep working. Rolling back before A6 would ignore the
  flag and expose legacy surfaces.
- **Why only Jaydeane:** Jaydeane owns the production service, account and
  billing; the deployment checklist requires explicit owner/founder approval and
  the repo's hard limits forbid agents from deploying.
- **Exact decision/action needed from Jaydeane:**
  1. Give written approval naming the exact commit/tree, change window,
     operator and pilot scope; approve the production deployment (and any
     redeploy) on the paid Render service.
  2. Authorise setting `ATLASIQ_PILOT_ONLY=true` (exact lowercase `true`) and
     the host environment in G04; confirm one instance and the persistent-disk
     topology.
  3. Confirm the rollback revision/image and a compatible verified backup, and
     state the rollback rule for any pre-A6 revision.
  4. Authorise the post-deploy verification below (or approve a specific
     operator to run it).
- **What Bianca/agents do immediately after:** once authorised and given access,
  run the [pilot deployment checklist](../pilot-deployment-checklist.md) HTTP
  checks: health `200`, `/` `200`, pilot assets `200`, blocked GET/POST routes
  `404 {"error":"Not found","request_id":...}` with matching `X-Request-ID` even
  with shared/pilot cookies, unauthenticated `/api/pilot/session` `401`, then
  pilot login/session/sites/readings/runway/export/audit/logout/manual/CSV
  import; verify the deployed commit and flag observation and record dated
  results. Until observed, keep stating live pilot-only state as unverified.
- **Current status:** **NOT APPROVED / NOT EXECUTED.** A198 at `610b31a` did not
  deploy or verify the host; live flag value, deployed commit and hosted
  pilot-route behaviour remain unknown/unverified; local gating and checklist
  tests are the only evidence.
- **Evidence:** [pilot-deployment-checklist.md](../pilot-deployment-checklist.md),
  [deploy/render/README.md](../../deploy/render/README.md),
  [operations-runbook.md](../operations-runbook.md) section 10 gate 1,
  [CONTINUATION-ACCEPTANCE.md](CONTINUATION-ACCEPTANCE.md),
  [TASK-BOARD.md](TASK-BOARD.md) tasks 12/13.

### G03 — DNS/TLS and the approved public HTTPS origin

- **What it is:** Choosing and making usable the public HTTPS origin for the
  pilot and fixing/accepting custom-domain certificate state. On 18 Dec 2026
  read-only checks recorded: `https://atlasiqco.com` exited 35 (TLS internal
  error, no peer certificate); `https://www.atlasiqco.com` exited 60
  (certificate subject `*.netlify.app` did not match the host); the Netlify CNAME
  target served the marketing page over a valid `*.netlify.app` certificate; the
  apex was not HSTS-preloaded. The Render provider HTTPS hostname requires no
  corporate DNS edit per the deployment README, while a custom
  `atlasiqco.com` hostname requires verified domain control and approval of the
  exact DNS record while preserving the website and mail records. A mining-demo
  doc also records that a subdomain was selected as a proposal and that
  registrar/DNS/web-host ownership is unverified. Current live DNS/TLS state on
  19 Dec is **unknown** (A17 did no probes).
- **Why only Jaydeane:** only the founder controls the registrar/DNS, Netlify or
  web-host account and certificate ownership; DNS/TLS/certificate changes are
  explicitly outside agent authority and require account access/approval.
- **Exact decision/action needed from Jaydeane:**
  1. Decide whether the pilot uses the provider HTTPS origin
     (`atlasiq-cloud.onrender.com`, no DNS change) or a specific custom
     hostname/subdomain such as the proposed `demo.atlasiqco.com`; record the
     exact approved origin.
  2. If a custom hostname is chosen, verify and attest control of the
     registrar/DNS and web-host account, approve the exact DNS record(s) and
     certificate provisioning, and preserve the existing website and all mail
     records. Authorise repair of the apex/`www` TLS configuration separately if
     the public site is to be claimed live.
  3. Approve who may make the change (founder or explicitly named publisher) and
     the rollback record for DNS.
- **What Bianca/agents do immediately after:** only after authorisation, prepare
  the exact provider-generated record for review and record the change; run
  read-only certificate-validating checks (no `--insecure`, no HTTP downgrade)
  against the approved origin and record dated results; update deployment/claims
  docs; use the provider HTTPS origin in any interim statement and never claim
  the custom domain works until verified.
- **Current status:** **OPEN / UNKNOWN CURRENT STATE.** A198 performed no DNS/TLS
  probes or changes; 18 Dec observations show custom-domain TLS validation
  failing and provider HTTPS origin responding; no DNS or certificate change
  has been made or is authorised. The tested Netlify target served the site but
  its policy routes returned 404 (see G06).
- **Evidence:** [claims-continuation.md](claims-continuation.md) read-only
  website verification, [ops-monitoring-runbook.md](../ops-monitoring-runbook.md)
  failure modes and gaps, [deploy/render/README.md](../../deploy/render/README.md),
  [deploy/mining-demo/README.md](../../deploy/mining-demo/README.md),
  [CONTINUATION-ACCEPTANCE.md](CONTINUATION-ACCEPTANCE.md) gate 6.

### G04 — Host secrets and environment configuration

- **What it is:** Confirming and placing the production environment/secrets in
  Render's secret manager and keeping them out of the repo, chat, logs and
  output. Documented variables include `ATLASIQ_ACCESS_TOKEN` (32+ character
  shared-demo token; blueprint generates a random value), `OPENAI_API_KEY` and
  `OPENAI_MODEL` only if paid AI is approved, `ATLASIQ_CLOUD_AUTO_AI` (default
  `false`), `ATLASIQ_CLOUD_DAILY_ATTEMPTS` (1–24, blueprint default 8),
  `ATLASIQ_PILOT_ONLY` (`false` blueprint default; must be `true` for a real
  pilot) and the exact HTTPS `ATLASIQ_PUBLIC_ORIGIN` with
  `ATLASIQ_DATA_DIR` on the persistent disk. The cloud entrypoint does not load
  a Mac credential file. Live values are **unknown**; the repo contains no
  secrets, and no paid model key is configured in the reviewed checkout.
- **Why only Jaydeane:** only the founder owns the Render/OpenAI accounts and
  secret vault, and only the founder can enter, rotate or pay for credentials;
  agents must never see, print, commit or invent secrets.
- **Exact decision/action needed from Jaydeane:**
  1. In the Render secret manager, set/confirm the exact values (never send
     them through chat or commit them): generate/rotate a 32+ character
     `ATLASIQ_ACCESS_TOKEN`, confirm the chosen `ATLASIQ_PUBLIC_ORIGIN` from
     G03, confirm `ATLASIQ_DATA_DIR` and the persistent disk, set exact
     `ATLASIQ_PILOT_ONLY=true`, and keep `ATLASIQ_CLOUD_AUTO_AI=false` unless
     G11 is separately approved.
  2. If paid AI is approved under G11, enter `OPENAI_API_KEY` and `OPENAI_MODEL`
     in the secret manager only, and confirm the account-level usage/billing
     limit.
  3. Confirm one instance, the service plan/budget and who may rotate or redeploy
     secrets; record only variable names and observed safe states in the
     operator log, never values.
- **What Bianca/agents do immediately after:** after approval/deployment, use
  read-only checks (for example `scripts/ops_check.py`) that report only flag
  states and never secret values; verify the chosen Host/Origin, pilot-only
  responses and cookie flags over HTTPS per G02; check no secret appears in
  repo/logs/docs; update the deployment checklist with dated observations.
- **Current status:** **NOT VERIFIED.** A198 did not read or change host secrets;
  live Render env/secrets remain unknown; blueprint defaults are demo-safe
  (`PILOT_ONLY=false`, `AUTO_AI=false`); repo secret scan records and review are
  historical and do not prove current host values.
- **Evidence:** [deploy/render/README.md](../../deploy/render/README.md),
  [pilot-deployment-checklist.md](../pilot-deployment-checklist.md),
  [ops-monitoring-runbook.md](../ops-monitoring-runbook.md) sections 2/4/10,
  [CONTINUATION-ACCEPTANCE.md](CONTINUATION-ACCEPTANCE.md) gates 1/3.

### G05 — Pricing and commercial terms confirmation

- **What it is:** Confirming the actual commercial offer before any quote,
  agreement or invoice. The current one-pager proposes AUD 2,950 fixed founder
  pilot (first three sites, with reference/case-study asks) / AUD 4,950 standard
  pilot, post-pilot from AUD 1,500/site/month, 50% on kickoff and 50% on week-4
  review, one site/one corridor/four weeks, and success criteria of ±10% on 80%
  of shadow days, one named faster/different decision, and under 15 minutes/day
  effort. All are explicitly proposals; there are no customers, pilots or
  revenue. Contracting entity/ABN/business structure, GST/tax treatment,
  invoicing method, insurance, liability, cancellation/termination, IP/name
  checks and lawyer review are open. The offer also contains stronger wording
  than the claims register supports (for example “live use”, “what to do”, and
  unconditional sharing/deletion wording) that the claims register recommends
  amending before external use.
- **Why only Jaydeane:** the founder is the contracting party/accountant/tax and
  pricing owner; the pipeline says nobody else quotes price or dates and pilot
  conversations are founder-led. Agents cannot sign, invoice, promise outcomes
  or commit commercial terms.
- **Exact decision/action needed from Jaydeane:**
  1. Confirm the final pilot price(s), whether the founder discount applies and
     its reference/case-study conditions, GST/tax treatment, payment
     milestones/invoice method, four-week scope, evaluation/success criteria,
     cancellation/refund/termination, liability/insurance position and whether
     to obtain accountant/lawyer review.
  2. Confirm the contracting entity, ABN/business structure and contact details;
     confirm ownership/name/trademark/domain checks and the authorised signatory.
  3. Approve corrections to the offer/claims wording before it is used
     externally, and confirm that no price/dates/results are quoted without
     explicit approval.
- **What Bianca/agents do immediately after:** update the offer/claims docs only
  to match the written founder decision; prepare a lawyer/accountant review
  packet and correct unsupported wording in drafts; keep outreach free of price,
  dates and outcome promises; do not sign, invoice, charge or send a proposal
  without separate founder authorisation.
- **Current status:** **PROPOSAL ONLY / NOT CONFIRMED — PRICING DECISION OPEN.**
  No signed contract, customer, pilot or revenue; entity/ABN/GST/insurance/legal
  review not recorded in repo; willingness to pay unvalidated; Jaydeane must
  decide and record final pricing/terms (no agent may quote or change price).
- **Evidence:** [atlasiq-pilot-offer.md](atlasiq-pilot-offer.md),
  [atlasiq-commercial-readiness.md](atlasiq-commercial-readiness.md),
  [pilot-claims-register.md](../pilot-claims-register.md) C07/C09/C10,
  [CONTINUATION-ACCEPTANCE.md](CONTINUATION-ACCEPTANCE.md) gate 5,
  [atlasiq-pilot-pipeline.md](atlasiq-pilot-pipeline.md).

### G06 — Public legal/privacy pages and website claims

- **What it is:** Reviewing and publishing accurate terms/privacy pages and
  public claims. A local draft exists with explicit `[brackets]` for legal
  entity, ABN, contact email, hosting region/provider and analytics/cookies, and
  says it is not legal advice and must be lawyer-reviewed before any paying
  pilot signs. Read-only checks on 18 Dec against the Netlify CNAME target found
  `/privacy`, `/terms`, `/terms-of-use` and `/legal` returned **404**; the
  custom `atlasiqco.com` / `www` paths could not be inspected through
  certificate validation. The claims register marks current website/policy
  verification **Blocked** and warns against repeating “no policies” or
  “policies exist” as a current custom-domain verdict. Website photography
  licences are also Needs review.
- **Why only Jaydeane:** only the founder can supply the legal entity/ABN/contact
  and approve legal wording/publication on the website hosting account; agents
  cannot publish DNS/web changes or give legal advice.
- **Exact decision/action needed from Jaydeane:**
  1. Fill the entity, ABN, contact channel, hosting/backup region/provider,
     analytics/cookies and effective-date facts in the draft; confirm whether a
     lawyer will review terms/privacy and the pilot agreement.
  2. Confirm the public website claims are honest (prototype, synthetic demo,
     no customers/pilots/revenue; no implied endorsements, accuracy, savings or
     live operational guarantees), approve synthetic-data labels and photo
     credits/licences, and approve exact published text.
  3. Authorise publication on the chosen website host after G03 TLS/paths are
     fixed or explicitly decide to keep the site unpublished/under development;
     record the publication decision and version/date.
- **What Bianca/agents do immediately after:** finalise drafts only with founder
  facts; after authorisation publish through the approved host; re-run read-only
  certificate-validating checks of the policy URLs and claims; update
  claims/register docs with dated observations and do not claim live policies
  before they are observed.
- **Current status:** **DRAFT / NOT PUBLISHED.** Draft placeholders unfilled;
  policy paths 404 on tested Netlify target on 18 Dec; custom domain TLS blocked;
  legal review and current public verification outstanding.
- **Evidence:**
  [atlasiqco-terms-privacy-positioning-draft.md](atlasiqco-terms-privacy-positioning-draft.md),
  [claims-continuation.md](claims-continuation.md),
  [pilot-claims-register.md](../pilot-claims-register.md) C14/C15,
  [provider-rights-register.md](provider-rights-register.md) website
  photography row, [CONTINUATION-ACCEPTANCE.md](CONTINUATION-ACCEPTANCE.md)
  gates 3–6.

### G07 — Frontend UI via Codex and final UI acceptance

- **What it is:** The assignment names frontend UI via Codex, but repository
  evidence records **no Codex frontend deliverable or frontend assignment**. The
  existing pilot UI is the OpenCode-built `/pilot` portal wired to
  `/api/pilot/*`; local HeadlessChrome 148 QA reported 35/35 browser checks and
  39/39 HTTP checks, and a bounded independent portal review found no P0/P1
  after fixes. However Safari/WebKit and axe/accessibility conformance remain
  **unverified**, and the separate A2 Codex independent security review assigned
  18 Dec has no report at the named path
  (`docs/agent-team/reviews/codex-auth-ingestion-review.md` absent). Therefore
  both “Codex builds/owns UI” and “Codex has accepted the UI/security” are
  **unknown/not established**.
- **Why only Jaydeane:** the Codex/ChatGPT app is only prompted by Jaydeane;
  Bianca cannot control his screen or spawn Codex, and founder decides whether
  to fund/require another UI build or accept the existing portal and its
  residual browser/accessibility/security risk.
- **Exact decision/action needed from Jaydeane:**
  1. Decide whether Codex will (a) build/redesign/review the frontend UI or
     (b) the existing `/pilot` portal is accepted for the pilot, and record the
     choice. If Codex is to act, prompt Codex and specify the exact scope, files
     it may touch, acceptance criteria and deadline so Bianca can write a
     non-overlapping task.
  2. Decide whether Safari/WebKit and axe/accessibility checks and the A2 Codex
     auth/ingestion security review are required before pilot data; if yes,
     prompt/authorise those reviews.
  3. Accept or reject the remaining UI limitations (Chromium-only QA, no
     screen-reader/WCAG certification, legacy `?pilot=1` synthetic path vs
     `/pilot` portal).
- **What Bianca/agents do immediately after:** record the founder decision in
  AGENT-COMMS/TASK-BOARD; if a Codex lane is authorised, assign/scope it and
  keep other lanes off frontend files; if existing portal is accepted, record
  the bounded acceptance and limitations; continue local frontend tests/browser
  checks only when assigned; do not claim Codex UI work or A2 review exists
  until a report/commit is on main.
- **Current status:** **UNKNOWN / OPEN — CODEX FRONTEND PARKED.** No Codex
  frontend deliverable in repo; A182-A198 lanes are backend/docs-only and did
  not touch frontend/UI/styles/templates; existing portal locally tested and
  bounded-reviewed; Safari/WebKit, axe and A2 Codex review outstanding.
- **Evidence:**
  [portal-independent-review.md](reviews/portal-independent-review.md),
  [pilot-portal-browser-qa.md](../pilot-portal-browser-qa.md),
  [AGENT-COMMS.md](AGENT-COMMS.md) A2 assignment and open-review notes,
  [TASK-BOARD.md](TASK-BOARD.md) task 10 and log.

### G08 — Provider data rights and attribution

- **What it is:** Commercial-use permission, attribution and export/redistribution
  decisions for every enabled third-party dependency. The
  [provider-rights-register.md](provider-rights-register.md) records:
  **Blocked** — Open-Meteo free endpoint (evaluation/non-commercial, no
  commercial licence configured), VicEmergency (terms restrict commercial
  reproduction; active fetch still runs even when public-origin display is
  excluded), and BOM warnings if the legacy desk is enabled. **Needs review** —
  USGS, GDACS (March 2025 terms saved but not interpreted), NASA EONET, Main
  Roads WA CC BY 4.0, ADSB.lol ODbL, GDELT, OpenFreeMap/OpenMapTiles/OSM,
  OpenAI model path, legacy JMA/ARTC feeds, website photography. Only permissive
  vendored code/fonts/MapLibre/deck/Natural Earth notices are recorded as
  cleared subject to retained notices and founder sign-off. **No approver has
  signed any row.** Collection in `--monitor` starts providers unconditionally;
  VicEmergency is fetched regardless of display exclusion; exports can inherit
  third-party records without a consolidated credits block.
- **Why only Jaydeane:** founder is the named approver and budget/legal owner;
  only Jaydeane can decide to purchase a commercial licence, request written
  permission, accept terms or disable a feature for the pilot. Agents must not
  contact providers, purchase licences or declare rights cleared.
- **Exact decision/action needed from Jaydeane:**
  1. For each provider row, record an explicit choice: approve with terms
     version/date, attribution wording and caching/export conditions, or
     authorise disabling its fetch/display/export for pilot builds. Specifically
     resolve Open-Meteo (buy commercial subscription or disable all call paths),
     VicEmergency (written permission or disable fetch/cache/attribution) and
     BOM (licence or disable legacy desk).
  2. Review/record decisions for USGS, GDACS, NASA EONET, Main Roads WA,
     ADSB.lol (including ODbL export restriction), GDELT, OpenFreeMap/OSM
     (including no derived extraction), OpenAI terms/processing (also G11),
     JMA/ARTC legacy feeds and website photo licences.
  3. Approve adding required persistent attribution/consolidated export credits,
     and approve/fund any paid licence or tile provider if chosen.
- **What Bianca/agents do immediately after:** for each approved decision, either
  update the register with named approver/date/terms reference or create a
  bounded engineering lane to disable uncleared providers and add credits/export
  restrictions with tests; ensure paid-pilot configuration enables only approved
  providers; re-review before claiming commercial use; keep register honest
  about unknowns.
- **Current status:** **NOT CLEARED.** Blocked/Needs review rows above; no
  approvals recorded; no provider terms fetched or negotiated by A17.
- **Evidence:** [provider-rights-register.md](provider-rights-register.md),
  [claims-continuation.md](claims-continuation.md),
  [pilot-claims-register.md](../pilot-claims-register.md) C11,
  [CONTINUATION-ACCEPTANCE.md](CONTINUATION-ACCEPTANCE.md) gate 4.

### G09 — Backup destination, encryption/keys, RPO/RTO and restore rehearsal

- **What it is:** An approved, tested backup/recovery programme for all pilot
  state. Cloud state spans `mining.sqlite3`, `auth.sqlite3` and `pilot.sqlite3`
  plus JSON state on the 1 GB Render disk. The repository `pilot_backup` helper snapshots a coherent local set
  (`auth.sqlite3`, `pilot.sqlite3`, optional `mining.sqlite3`) into a new
  directory using SQLite online backup, records SHA-256/size/integrity metadata
  in a manifest, verifies every snapshot/hash/integrity before creating a new
  restore target and reports `"encrypted": false`; local synthetic integrity and
  negative proofs exist (A14/A42/A73/A98 and later local proof lanes). There is
  no schedule, offsite storage, encryption/key management, retention job,
  deletion propagation, alerting or cloud/production restore rehearsal. The operations
  runbook proposes daily full sets, client-side-encrypted offsite storage with
  keys outside repo/bucket and at least two custodians, least-privilege access,
  retention of 7 daily / 4 weekly / 3 monthly, RPO ≤24 h and RTO ≤4 h, periodic
  isolated restore rehearsal, and an execution path on Render with writers
  quiesced for a coherent three-database set. Whether Render disk snapshots are
  enabled is unknown; the local synthetic drill is not production recovery.
- **Why only Jaydeane:** founder must choose and pay for the destination,
  approve key ownership/custodians, region/residency, retention and recovery
  targets, and authorise access to production for backup/restore rehearsal; only
  the founder owns cloud accounts and recovery risk.
- **Exact decision/action needed from Jaydeane:**
  1. Choose the encrypted offsite destination/region, client-side encryption
     and key-management approach, key custodians/recovery procedure and access
     roles; authorise any storage cost.
  2. Approve the backup execution path on Render (one-off job, shell or provider
     snapshot) including how writers are quiesced for the three-database set,
     schedule, retention/RPO/RTO and alert ownership (coordinated with G10/G12).
  3. Authorise an isolated production-like restore rehearsal once a backup path
     exists, and approve the measured RPO/RTO and cutover procedure.
- **What Bianca/agents do immediately after:** implement/configure the approved
  backup job or runbook procedure in a separate assigned lane; test on a
  non-production copy first; record hashes, integrity, encrypted status,
  destination/key identifiers (not key material) and measured restore results
  outside the repo; update runbook/claims only with observed evidence. Until
  then state that pilot data is not backed up.
- **Current status:** **LOCAL SYNTHETIC PROOF ONLY — PRODUCTION NOT IMPLEMENTED
  / UNVERIFIED.** No automated cloud backup, encryption, keys, retention,
  offsite copy or production restore rehearsal; local synthetic `pilot_backup`
  helper/negative proofs only (`encrypted:false`, does not quiesce writers and a
  pre-deletion snapshot can retain deleted data).
- **Evidence:** [operations-runbook.md](../operations-runbook.md) sections 5–6
  and 10 gates 2–4, [ops-monitoring-runbook.md](../ops-monitoring-runbook.md)
  sections 5–6/10, [backup-history-continuation.md](backup-history-continuation.md),
  [reviews/backup-independent-review.md](reviews/backup-independent-review.md),
  [pilot-claims-register.md](../pilot-claims-register.md) C12,
  [CONTINUATION-ACCEPTANCE.md](CONTINUATION-ACCEPTANCE.md) gate 2.

### G10 — Monitoring, alert routing and on-call ownership

- **What it is:** Concrete monitoring/alerting and named incident ownership.
  There is no uptime alerting, error tracking, status page, cost alert or
  application access log configured; A8 adds per-request IDs and structured
  stderr error lines only, with log capture/retention unverified. The runbook
  proposes external uptime probing of the exact HTTPS `/api/health` without
  tokens, Render deploy/instance notifications, billing and OpenAI usage
  alerts, and named on-call/backup/security/incident owners with thresholds and
  response expectations; all owner fields are placeholders. Choosing a tool or
  creating an external account is a founder decision and must not be signed up
  silently.
- **Why only Jaydeane:** only the founder can approve accounts/sign-ups, spend
  and alert routing to his phone/email, and name himself/his delegate as
  on-call and incident owner for a solo-run pilot.
- **Exact decision/action needed from Jaydeane:**
  1. Choose the monitoring/error/log tools (free or paid) or explicitly accept
     manual-only monitoring for the pilot; authorise any account sign-up needed
     and whose name/contact receives alerts.
  2. Approve uptime endpoint/thresholds (for example two consecutive failures on
     `/api/health`), Render notifications, billing/OpenAI spend alerts, log
     privacy/retention and alert routing.
  3. Name primary/backup on-call, security incident owner and response-time
     expectations; confirm status-honesty commitment to pilot customers.
- **What Bianca/agents do immediately after:** configure only the approved
  accounts/routes, send and record a test alert, document endpoints/owners/
  thresholds and log-retention limits in the ops runbook, ensure probes contain
  no tokens or customer data, and keep manual checks until an alert is observed.
- **Current status:** **NOT CONFIGURED.** No alerting/status page/error tracker/
  access log; owners are placeholders; hosted log retention unknown.
- **Evidence:** [ops-monitoring-runbook.md](../ops-monitoring-runbook.md)
  sections 2/7/10, [deploy/render/README.md](../../deploy/render/README.md),
  [operations-runbook.md](../operations-runbook.md) section 10 gate 5,
  [CONTINUATION-ACCEPTANCE.md](CONTINUATION-ACCEPTANCE.md) gate 1.

### G11 — Model/AI spending policy and automatic AI

- **What it is:** Explicit policy for paid AI/model use and the live cloud
  flags. `ATLASIQ_CLOUD_AUTO_AI` defaults to `false`; if `true`, startup
  re-enables model monitoring and requires both model variables. The daily
  attempt cap (`ATLASIQ_CLOUD_DAILY_ATTEMPTS`, 1–24, blueprint 8) is an attempt
  limit, **not** an account-wide monetary budget, and legacy AI paths may be
  separate. The live value/cap, OpenAI project usage limit and budget are
  unknown/not configured; no model key is configured in the reviewed checkout.
  The provider register marks the OpenAI path **Needs review** (terms version/
  date, retention/training, processing location/subprocessors unrecorded; no
  customer operational inputs approved by default). Explicit interface actions
  can enable live agents while the process is running even when autostart is
  false.
- **Why only Jaydeane:** founder owns the OpenAI account, billing, keys and
  risk decision to send any data to a third-party model; no agent may spend,
  call a paid provider, purchase credit or accept processing terms.
- **Exact decision/action needed from Jaydeane:**
  1. Confirm `ATLASIQ_CLOUD_AUTO_AI=false` on the live service or explicitly
     approve `true` with a written policy; set/approve the daily attempt cap and
     a real account-level OpenAI usage/budget limit and billing alerts.
  2. If any paid AI is approved, enter the key/model only in Render's secret
     manager, approve which features may call it and whether any customer input
     may ever be sent (default: no customer operational data), and record
     OpenAI terms/date, retention/processing/residency position.
  3. Authorise any single paid verification call with receipts, or explicitly
     keep AI off for the pilot.
- **What Bianca/agents do immediately after:** record observed safe flag states
  (never values), verify no paid call/auto-enable occurred, ensure pilot flows
  do not send customer data to a model without explicit approval, keep
  `store:false`/read-only tool boundaries intact, and update provider
  register/runbook with the written policy. Do not make a model call without
  approval.
- **Current status:** **DEFAULT OFF / LIVE STATE UNKNOWN.** No key in reviewed
  checkout; budget/spend policy and OpenAI terms unrecorded; local model
  verification is not cloud access.
- **Evidence:** [deploy/render/README.md](../../deploy/render/README.md),
  [pilot-deployment-checklist.md](../pilot-deployment-checklist.md),
  [ops-monitoring-runbook.md](../ops-monitoring-runbook.md) sections 2/7/10,
  [provider-rights-register.md](provider-rights-register.md) OpenAI row,
  [operations-runbook.md](../operations-runbook.md) section 10 gate 7.

### G12 — Retention, deletion, offboarding, processors and residency policy

- **What it is:** Written data-lifecycle and privacy policy covering pilot
  readings, auth/session/audit records, exports, backups and processors. There
  is no automated retention job; the proposed schedule (pilot active, audit
  retained pilot term + 90 days, backup expiry aligned) is unapproved. A
  session-authenticated confirmed route can delete one site's readings in one
  transaction with a `data_deletion` audit row; operator per-user lifecycle
  `reset-password`/`disable-user`/`enable-user` exists (A43, tenant-scoped,
  revoking that user's sessions) and later local deletion/audit/re-creation
  proofs exist (A72/A184/A186/A190/A192). Earlier audit rows still retain
  reading snapshots, and there is no bulk/tenant/account deletion route,
  tenant-wide force-logout-all, audit redaction/retention job or offboarding
  erasure/backup-destruction script. Hosting is
  recorded as Render Singapore (a dated checkpoint, not proof of every
  backup/processor location); backup residency, processor/model access,
  customer data ownership, deletion exceptions and privacy wording are open.
- **Why only Jaydeane:** founder must set customer commitments/retention
  periods, approve processors/residency and deletion/offboarding exceptions, and
  authorise any production deletion or account-recovery procedure; agents must
  not make unconditional confidentiality/deletion promises or delete live data.
- **Exact decision/action needed from Jaydeane:**
  1. Approve retention periods per data class (active pilot, auth/audit,
     exports, backups), whether auth/audit rows or reading snapshots may be
     removed/redacted on request, backup deletion exceptions and tenant
     offboarding/export/revocation policy.
  2. Approve processor/model access, hosting/backup residency and customer-facing
     privacy/terms wording (with legal review), including discontinuing
     unconditional “never shared/deleted on request” claims until supported.
  3. Authorise implementation of bulk tenant/account deletion, password reset
     and session revocation/offboarding tooling/procedures (or an approved
     one-off script) for operation after review.
- **What Bianca/agents do immediately after:** draft the approved policy text
  and update claims/runbook; open a bounded engineering lane for approved
  lifecycle/revocation tooling with synthetic tests and audit behavior; keep
  site deletion disclosure accurate (prior audit snapshots remain); verify
  offboarding on disposable data before production use; do not delete live data
  without explicit authorisation.
- **Current status:** **NOT RESOLVED.** Only per-site readings deletion (operator
  API; CLI has no delete command) and per-user A43 lifecycle operations exist;
  no automated retention/bulk/tenant/account/audit/backup deletion or tenant-wide
  revocation tooling; privacy draft placeholders and policy publication open
  (G06); residency beyond dated hosting note unknown; founder policy decision
  required.
- **Evidence:** [operations-runbook.md](../operations-runbook.md) sections 9–10
  gates 6/8/9, [ops-monitoring-runbook.md](../ops-monitoring-runbook.md)
  sections 4/10, [CONTINUATION-ACCEPTANCE.md](CONTINUATION-ACCEPTANCE.md)
  gates 2–3, [pilot-claims-register.md](../pilot-claims-register.md) C13/C14,
  [claims-continuation.md](claims-continuation.md).

### G13 — Support contact and escalation expectations

- **What it is:** A real, monitored support contact/channel, escalation path and
  response-time expectation for pilot customers. The ops runbook records that
  the support contact and escalation email are not published and are a founder
  placeholder to fill before onboarding; the commercial-readiness plan requires
  a monitored support address on the founder's domain with a response promise
  sustainable solo, plus incident/status-honesty expectations. No contact may be
  invented in customer-facing material.
- **Why only Jaydeane:** the founder is the sole support/on-call person and must
  provide/own the monitored channel and commit to response hours; agents cannot
  create accounts, publish contact details or promise service levels.
- **Exact decision/action needed from Jaydeane:**
  1. Provide the approved monitored support channel and escalation route for
     pilot customers, and approve exact wording to publish in the offer/portal
     or onboarding pack.
  2. State support hours/response expectation (keep it sustainable solo),
     backup/escalation path and incident notification approach.
  3. Authorise any support mailbox/alias creation or website update.
- **What Bianca/agents do immediately after:** add the approved contact and
  escalation expectation to the onboarding/runbook docs (no invented address),
  ensure monitoring alerts (G10) route to the named owner, include it in pilot
  onboarding, and test that the channel is monitored before any real customer
  receives it.
- **Current status:** **NOT PROVIDED.** Support contact/escalation placeholders
  unfilled; no pilot customer exists.
- **Evidence:** [ops-monitoring-runbook.md](../ops-monitoring-runbook.md)
  section 10 gaps, [operations-runbook.md](../operations-runbook.md) sections
  7/10, [atlasiq-commercial-readiness.md](atlasiq-commercial-readiness.md) P0
  support and operations, [atlasiq-pilot-offer.md](atlasiq-pilot-offer.md).

### G14 — Disk headroom, capacity and hosting budget owner

- **What it is:** Capacity/budget policy for the live Render service: one
  instance, `0.5c-512mb`, 1 GB persistent disk at `/var/data`; the plan cost was
  approved on 12 Dec 2026 (about US$7.25/month before tax), but disk-headroom
  alert thresholds, resize trigger, emergency resize authority/budget and
  capacity owner are open. The ops runbook records disk-full as a failure mode
  needing founder approval to expand/clean; hosted 512 MB load/soak remains
  unverified (A9 is loopback-only). Horizontal scaling is not allowed for this
  SQLite layout.
- **Why only Jaydeane:** changing plan/disk/instance size or spending on
  infrastructure requires the founder's budget approval and account access.
- **Exact decision/action needed from Jaydeane:**
  1. Approve disk usage alert thresholds and where they route (with G10), the
     resize trigger, an emergency resize budget/authority, and who monitors disk
     headroom.
  2. Decide whether to approve/fund a hosted load/soak test or a plan resize
     before pilot, and confirm the monthly recurring budget including backup
     storage (G09) and optional monitoring (G10).
  3. Confirm no horizontal scaling and no second API process on the same data
     directory.
- **What Bianca/agents do immediately after:** document approved thresholds and
  resize procedure in the ops runbook; configure alerts only after G10 tool
  approval; run hosted checks only when authorised and record observed results;
  report disk growth and request approval before resizing or deleting data.
- **Current status:** **OPEN.** Plan/disk documented; thresholds, alert wiring,
  resize budget/owner and hosted load/soak unverified.
- **Evidence:** [deploy/render/README.md](../../deploy/render/README.md),
  [ops-monitoring-runbook.md](../ops-monitoring-runbook.md) sections 10/12,
  [operations-runbook.md](../operations-runbook.md) section 10 gate 11,
  [AGENT-COMMS.md](AGENT-COMMS.md) A9 limits.

### G15 — Qualified pilot site, founder-led discovery and data permissions

- **What it is:** An actual pilot opportunity and permission to use its data.
  Repository evidence records **no qualified pilot, interested buyer or
  reachable contact**; buyer contactability/employment/replies/outcomes are
  unverified and all 20 buyer review fields are blank. The plan targets
  founder-led listen-first calls (20 calls → 5 qualified → 3 pilot conversations
  → 1 paid pilot signed by end Feb 2027), requires one site's fuel/supply owner,
  pain, budget path and permissioned stock/burn/reserve/delivery data, and says
  pricing/scope/pilot conversations are Jaydeane-only. The offer requires a
  named client contact and backup, written pilot agreement, permission for
  anonymised aggregated learnings, and data return/deletion at pilot end; a real
  anonymised case is recommended to replace the synthetic demo only with
  permission. Before real operational data, buyer readiness separately requires
  approved security/tenant isolation, ingestion, privacy/retention, restore
  evidence, source rights and written scope.
- **Why only Jaydeane:** founder-led conversations, relationship/negotiation
  authority, customer permission and signature are Jaydeane's; agents cannot
  contact buyers, invent a customer/site/data or sign an agreement.
- **Exact decision/action needed from Jaydeane:**
  1. After G01 approval, hold/authorise the listen-first buyer conversations
     and qualify one site's fuel/supply owner, corridor pain, budget path and
     willingness to run a scoped paid shadow pilot.
  2. Obtain explicit written permission for the pilot data scope, handling/
     retention/deletion terms, and any anonymised case-study/demo use; complete
     the pilot agreement per G05/G12 before any real data is entered.
  3. Confirm the site/corridor, minimum data set, success/evaluation method and
     whether a real anonymised case may replace synthetic demo values.
- **What Bianca/agents do immediately after:** prepare the onboarding backend
  checklist/data request only for the approved site; after written agreement and
  all gates is recorded, provision the tenant/user on the approved host, load
  only the permitted data, keep synthetic vs real labels clear, keep customer
  data out of repo/tests, and log scope decisions without pasting PII into Git.
- **Current status:** **NOT ESTABLISHED — OUTREACH PAUSED.** No customer/pilot/
  qualified site; synthetic demo only; proposed calls/pricing/success criteria
  are proposals; buyer outreach is paused by Jaydeane 2026-12-21 and must not be
  resumed or contacted.
- **Evidence:** [buyer-top20-readiness.md](buyer-top20-readiness.md),
  [atlasiq-pilot-pipeline.md](atlasiq-pilot-pipeline.md),
  [atlasiq-pilot-offer.md](atlasiq-pilot-offer.md),
  [email-improvement-signals.md](email-improvement-signals.md),
  [pilot-claims-register.md](../pilot-claims-register.md) C07–C10.

### G16 — Final security acceptance and residual-risk sign-off

- **What it is:** Founder acceptance of the final security/operational evidence
  and any residual risk before real customer data. Bounded local reviews exist
  (independent HTTP review, portal review, security continuation, backup review;
  extensive local test runs), but production security acceptance is not
  established. A2 Codex independent security review of auth + ingestion remains
  absent from the repo. Local backend/evidence lanes through A193 are recorded
  DONE (including auth/tenancy, ingestion/runway, reliability/backup local
  proofs, API/OpenAPI contracts, log redaction, deletion/audit immutability
  and local backup proofs; full local synthetic suite recorded 1017 OK
  skipped=1 at `610b31a`), but independent security acceptance, Codex/A2 review,
  live production verification of deployment/flag/headers/HSTS/secret state and
  founder residual-risk acceptance are still open. The claims register marks “secure /
  production ready / compliant” **Blocked**.
- **Why only Jaydeane:** founder decides whether to require the independent
  Codex review or any paid external review, whether residual risks are accepted
  for a scoped pilot and when evidence is sufficient; he also must prompt Codex
  and authorise any security spend/account.
- **Exact decision/action needed from Jaydeane:**
  1. Prompt/require the A2 Codex auth + ingestion review (or explicitly record
     accepting its absence) and any other independent security/accessibility
     review wanted before a pilot.
  2. When A13–A15, A2 and the remaining engineering/ops items land, review
     their evidence and record a written residual-risk decision: scope, accepted
     limitations, conditions for real data, date and approver.
  3. Decide whether dependency audit, immutable image digest pin, richer
     health/readiness or hosted load/soak are mandatory before pilot or can be
     tracked as pilot conditions; authorise any paid tool/spend.
- **What Bianca/agents do immediately after:** compile the final evidence list
  and open-item tracker without overwriting active-lane files; ensure active
  lanes finish and publish DONE with exact test counts; schedule only assigned
  fix/review tasks; record the founder's dated acceptance and limitations in
  AGENT-COMMS/claims register; keep pilot data synthetic/local until written
  acceptance and the other gates are recorded.
- **Current status:** **OPEN / UNKNOWN.** Substantial local bounded tests/reviews
  and evidence lanes through A193 are DONE, but A2 report is absent, production
  state/deployment/flag/secrets are unverified, and no founder residual-risk
  acceptance is recorded.
- **Evidence:** [AGENT-COMMS.md](AGENT-COMMS.md) A2 and current claims,
  [TASK-BOARD.md](TASK-BOARD.md) rows 15–20 and log,
  [CONTINUATION-ACCEPTANCE.md](CONTINUATION-ACCEPTANCE.md) gate 1,
  [pilot-claims-register.md](../pilot-claims-register.md) C13,
  [ops-monitoring-runbook.md](../ops-monitoring-runbook.md) section 10,
  [deploy/render/README.md](../../deploy/render/README.md) limits.

## Open items that are not founder-only decisions (not cleared here)

These are tracked elsewhere and do not reduce the founder gates above:

- Lane deliverables at the A198 `610b31a` base: many backend/evidence lanes
  A10-A190 are recorded DONE in [TASK-BOARD.md](TASK-BOARD.md) and
  [AGENT-COMMS.md](AGENT-COMMS.md) (including A12 auth/tenancy, A13
  ingestion/runway, A14 reliability/local backup helper, A16 onboarding
  checklist, A43 per-user lifecycle operations, A73 backup/restore integrity,
  A182-A190 reviews/CLI/CI/deletion/audit/runway proofs); A191 row 192 is active
  in another session and untouched; A182-A193 backend/evidence DONE entries do
  not clear any founder gate and their local limits remain recorded in their
  DONE entries. A2 Codex report is absent; hosted/production checks are not
  performed or claimed here.
- A2 Codex independent auth + ingestion security review (assigned, report not
  present in repo; founder prompt/choice covered in G07/G16).
- Engineering/ops follow-ups recorded as open: dependency audit/pip-audit,
  base-image digest pin, richer health/readiness, hosted 512 MB load/soak test,
  Mac Node runtime restore for frontend tests, and production verification of
  deployed commit/headers/HSTS/flag (see
  [ops-monitoring-runbook.md](../ops-monitoring-runbook.md) section 10 and
  [deploy/render/README.md](../../deploy/render/README.md)).

## Handoff

- **Founder:** work down G01–G16, recording each decision in the private
  decision/approval log with date, exact scope/version and approver; do not
  paste raw PII, secrets or contact lists into this repo.
- **Bianca/agents:** after each recorded founder decision, perform the stated
  post-approval action in a separate assigned lane, update the dated evidence in
  the linked documents, and never claim a gate is cleared until the evidence is
  observed and recorded.
- **This register:** evidence and status consolidation only. A17 prepared the
  original register; A198 refreshed it at base `610b31a`; A220 consolidated the
  single current Jaydeane-only list at `58dff6e` (Fly.io setup approved 21 Dec
  morning per assignment evidence; buyer outreach paused since 2026-12-21 02:08
  AWST). A198/A220 were docs-only, this file only, without touching frontend/UI/
  styles/templates, active lanes or upstream DONE entries. No code, deployment,
  DNS, secret, spend, sign-up, provider call, buyer contact, email sending or
  real customer data was changed by A17, A198 or A220; no gate is actioned,
  cleared or waived; buyer outreach must not be resumed by agents. **Verdict
  remains NOT YET READY FOR PILOTS.**
