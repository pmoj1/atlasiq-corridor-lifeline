# Buyer top-20 approval packet — preparation only

**Status:** PREPARATION ONLY — **NOT APPROVED — NOT SENT.** No buyer has been contacted, no message has been queued, and no sending, signup, spend, deployment or provider call has occurred in this lane.

**Date:** 19 December 2026 (AWST). **Owner:** OpenCode (A11). **Decision owner:** Jaydeane (founder).

**A473 backend evidence refresh (23 December 2026 AWST; preparation only, nothing sent):** docs-only refresh of the onboarding checklist and buyer packet evidence against the merged backend at A473 claim `6aedf8e0b1c44bedb8bb53db1a6517248bc6666c`; this packet remains **PREPARATION ONLY — NOT APPROVED — NOT SENT**, buyer outreach remains **HARD PAUSED since Jaydeane 2026-12-21 02:08 AWST**, and the verdict remains **NOT YET READY FOR PILOTS**. Current backend evidence: A467 contract audit records 31 implemented/documented operations (29 pilot operations over 26 pilot paths + 2 public probes) with 0 P0 gaps and P2 notes only; A466 proves synthetic onboarding e2e through wired login/invite/reset-token routes and module-level accept/password-change/MFA with cross-tenant denial; A468 proves local unencrypted backup/restore across shared private stores; A465 deployment smoke-check and A452 preflight are standalone preparation helpers only. Every capability claim is mapped to real files/symbols/routes/CLI/tests in `buyer-packet-readiness.md` section 6 and `pilot-onboarding-backend-checklist.md` section 14. **No candidate rows, names, companies, roles, emails, phone numbers, profile URLs, sites, corridors, prices, drafts, approval or sending were added or populated from repo evidence.** Jaydeane-only blockers remain one consolidated list in `buyer-packet-readiness.md` section 6.3 and `founder-gates.md`: Fly token secure-entry/deployment/DNS/TLS/SMTP secrets, Pricing/commercial terms, Codex frontend/final UI acceptance, buyer approval (G01), plus other open gates. Tendai-verified baseline cited honestly: **2266 tests OK, skipped=1 at `d2420f5`** (Tendai re-verifies the merged tree; A473 focused guard tests only).

**Honest baseline — keep in every conversation:** AtlasIQ is a solo-built working prototype for remote WA fuel runway: it leads with hours of fuel before reserve from a supplied reading and computed, deterministic options from that same reading (bring a delivery forward, emergency top-up, reduce burn, with assumptions and data still needed). Supplier names, prices, costs, lead times and feasibility are **not modelled** — operator to confirm. The demo uses **synthetic operational data**. There are **no customers, pilots or revenue yet**. The 0–100 score is supporting context only and never the headline; it is not a prediction or a calibrated probability. Proposed pilot pricing is a starting proposal for a later founder-led conversation, not a claim or first-touch message.

## 1. Purpose and authority

This packet gives Jaydeane one place to review and authorise the first buyer batch. It does **not** authorise any outreach, connection request, email, form submission, reply, purchase, channel upgrade or real customer data. Even a complete packet is only a proposal until Jaydeane gives the exact written approval in section 6.

**Repo data boundary:** The Git repository contains aggregate pipeline/readiness documentation, not the lead roster. Detailed organisation names, roles, recipient paths and review notes remain in the private vault (off-repo), as stated in [buyer-top20-readiness.md](buyer-top20-readiness.md). This packet therefore does **not** copy or invent candidate identities, emails, sites or replies. The candidate table is left unpopulated; it must be completed from the founder-approved private-vault records and then separately approved before any sending. Nothing here is a substitute for the founder's approval of the exact list and exact text.

## 2. Source inventory: what the repo does and does not contain

### Existing repo evidence used

| Source in repo | What it supports here |
|---|---|
| [buyer-top20-readiness.md](buyer-top20-readiness.md) | Aggregate screening only: 65 local source rows (20 buyer rows + 45 logistics rows); 20 retained organisation opportunities (13 mining operators, 3 fuel distributors, 3 freight operators, 1 services organisation); 119 logged email sends to 119 distinct addresses across 116 exact organisation labels; 145 historical master rows; 34 invitation-research records (25 logged invitations, 6 queued, 3 held); all 20 buyer send/reply fields blank; all 20 score zero for verified warmth; contactability, employment, replies, bounces and opt-outs unverified. Explicitly contains no organisation list, recipient identifiers or raw campaign records. |
| [atlasiq-pilot-pipeline.md](atlasiq-pilot-pipeline.md) | Dedupe rule (cross-check against prior sends; no double-touch), listen-first buyer-call path, prior role/company/corridor/reachability/warmth axes, intended segment mix, reply-triage rules and the rule that no send occurs without Jaydeane's approval. |
| [email-improvement-signals.md](email-improvement-signals.md) | Travis (Coursebox) feedback: talk to buyers first, aim for 20 listen-first calls with site supply/logistics/fuel managers, lead with the fuel-runway pain not the 0–100 score, no deck/CV attachments, keep the honest stage framing, and charge for the first pilot. Also records that buyer/operator feedback is not established yet and that replies so far were mostly investors, associations and gatekeepers. |
| [atlasiq-pilot-offer.md](atlasiq-pilot-offer.md), [atlasiq-commercial-readiness.md](atlasiq-commercial-readiness.md) | Honest-stage wording, proposed one-site/one-corridor four-week pilot, proposed pricing (founder $2,950 / standard $4,950 AUD ex GST) as a discussion proposal, and Travis feedback. No measured savings or customer outcome exists. |

### Missing from the repo (must stay private or be supplied by founder-approved records)

The repository does **not** contain any of the following, so this packet cannot populate candidate rows or rank named people from repo evidence:

- The 119-row sent log with recipient addresses/organisation labels, or the 145-row master lead list.
- The 20-row buyer batch-01 lead/tracker rows containing recorded names, companies, roles, profile references, notes or draft text.
- The 45 historical logistics rows with corridor/remit details, or the 34 LinkedIn invitation-research records and their outcomes.
- The private-vault detailed top-20 ranking, five organisation-level review drafts and any per-person notes.
- A unified suppression/opt-out register covering prior sends, declines, bounces, cross-channel invitations and permanent opt-outs.
- Account-reconciled replies, bounces, opt-outs and invitation outcomes (no mailbox, LinkedIn account or external site was accessed).
- Current-role/employment and contactability verification for any candidate; no buyer email addresses appear in the repo readiness summary.

**No names, companies, roles, emails, phone numbers, profile URLs, replies, sites or corridors have been created or inferred for this packet.** The private vault has the detailed organisation-level shortlist and review drafts, but its own note says not to copy them into Git; they were not copied. If the founder wants the private list used, review it in the vault, verify it against current suppression/history records, and provide the exact approved rows to the operator; do not paste raw campaign CSVs or PII into the repo.

## 3. Eligibility, dedupe and scoring rubric

### 3.1 Holds before scoring (a hold cannot be offset by a high score)

- **Prior contact:** anyone in the 119 logged sends or with logged LinkedIn invitations/queued/held activity is on hold for this cold batch. No second colleague, alternate channel or "better" message bypasses that hold. A reply may justify a separately approved response only after its actual content is checked.
- **Declines, opt-outs and bounces:** permanent stop; never re-pitch or route around by another channel/colleague. A missing or incomplete suppression register means the record is held, not clean.
- **Cross-channel overlap:** compare email address, person name/key, normalised organisation label, profile URL and known parent/subsidiary/trading aliases; one contact per organisation for batch 1. A zero exact-label match is not parent/domain/address clearance.
- **Unverified contactability or current role:** hold until a founder-approved, documented verification step confirms the recipient and role. Blank tracker fields prove only that a field is blank.
- **Consent/legal/channel basis:** no email fallback without a sourced address, approved consent/legal basis, suppression check and founder approval of channel and cadence. Historical personalised-note capacity is reported exhausted; live limits are unknown and must not be bypassed or bought without founder approval.

### 3.2 Scoring rubric (score only cleared research candidates)

Score each cleared candidate 0–3 or 0–2 on the four axes; total **0–10**. Absence of evidence scores **0**, never a guess. Scores are research-priority judgments, not conversion probabilities.

| Axis | Weight | 0 | 1 | 2 | 3 |
|---|---|---|---|---|---|
| **Owns fuel/supply pain** | 0–3 | No evidence or unknown remit | Adjacent/general operations, transport or sales remit | Recorded supply/procurement/logistics remit with plausible fuel exposure | Recorded direct fuel/supply ownership for a site or corridor, or a named problem-owner in discovery |
| **Budget proximity** | 0–2 | No budget/approval evidence | Adjacent procurement/operations role with plausible influence, or unverified path | Confirmed budget owner/approver for site fuel/supply or pilot (or strong written discovery evidence) | — |
| **WA corridor relevance** | 0–3 | No WA corridor or remote-site evidence | WA mining/freight/industrial context only | Recorded remote WA site or route likely dependent on a corridor | Verified site/corridor dependency and a specific disruption exposure |
| **Warm path** | 0–2 | Cold, no verified connection | Recorded mutual connection/mentorship/network path (for example Bloom/Travis/ECU per pipeline; not a candidate claim) | Verified positive reply, referral or accepted connection with an approved path to contact | — |

**Tie-breakers, in order:** explicit fuel/pain ownership → budget proximity → corridor/site evidence → data readiness (permissioned tank/stock/burn/reserve/delivery inputs) → original source order.

**Scoring rules:**
- Do not score an identity, company or site that is not recorded in an approved private source; do not convert a company description into evidence of fuel authority.
- Re-check the rubric fields for every candidate against the private-vault source before the founder approves any rank. The repo aggregate says 20 organisation opportunities were retained but provides no per-candidate fields, so no candidate can be scored here.
- One-line reason must cite recorded evidence (role remit, recorded site/corridor, or recorded warm path) and name the next discovery gap; never claim a shutdown, shortage or pilot interest that is not recorded.

## 4. Deduped candidate table and ranked top 20 (repo-evidence bounded)

**Rows populated from repo evidence: 0 of 20.** This is not a statement that no leads exist: the repo records 20 retained organisation opportunities in aggregate and 65 screened source rows, but intentionally contains no organisation list or recipient identifiers. The table below is the required structure; it stays empty until the founder approves use of the private-vault list and the private rows are verified against the holds and rubric.

| Rank | Name (only if recorded) | Company/org (only if recorded) | Role (only if recorded) | Fuel/supply pain (/3) | Budget proximity (/2) | WA corridor relevance (/3) | Warm path (/2) | Total (/10) | One-line evidence reason + next discovery gap | Hold/preflight status |
|---|---|---|---|---|---|---|---|---|---|
| — | No candidate rows available in repo evidence | No company rows available in repo evidence | No role rows available in repo evidence | — | — | — | — | — | Not scored: per-candidate fields are absent from repo evidence; do not invent names, companies, roles or sites. Private-vault detailed ranking exists off-repo and is not copied here. | HOLD — private-vault review, suppression/history check, current-role verification and founder approval all pending |

**Aggregate evidence only (not a candidate ranking):** repo readiness records 20 retained research opportunities: 13 mining operators, 3 fuel distributors, 3 freight operators and 1 services organisation. The proposed target mix was not met; missing candidates were not invented. All 20 recorded zero verified warmth; contactability and replies are unverified. The 119 logged sends were to 119 distinct addresses across 116 exact organisation labels; cross-channel and address-level dedupe still require private-register checks before any outreach.

**What the founder must do to turn this into a populated packet:** review the private-vault top-20 ranking and the five existing organisation-level review drafts, refresh/verify suppression and current-role status, complete the four-axis scores and one-line reasons for cleared rows only, then approve or amend the exact ordered list and first-five draft text. Until then every candidate is on hold and rank 0 is valid.

## 5. DRAFT outreach variants — DRAFT — NOT SENT

**Do not send. Do not paste into a sending tool until section 6 is completed.** These are three wording variants in the listen-first style from Travis's feedback: lead with the fuel-runway pain and "here are your options" from a real reading, ask one question about a real or table-driven shutdown/delay, no deck, no CV, no 0–100 score, no attachments, no pricing, no outcome promises, no invented facts, no invented supplier names/costs/feasibility claims (cost/feasibility not modelled — operator to confirm).

**Placeholder rule:** Because the repo has no recorded candidate names, companies, sites or corridors, the slots in `[BRACKETS]` are deliberately unfilled. The operator may replace them only with exact values from a founder-approved, verified private-vault row; never invent a site/corridor, infer a shutdown, or send with brackets. If no verified site/corridor is recorded, ask the founder before using the variant.

### Variant 1 — short direct message / connection-style note

```text
DRAFT — NOT SENT
Hi [FIRST NAME] — [RECORDED SITE/CORRIDOR] depends on fuel deliveries across long WA corridors. AtlasIQ is a working prototype showing hours of fuel before reserve. What did your team have to decide the last time a fuel delivery was delayed or a corridor shut? Synthetic demo data only; no customers yet.
```

*Use when a short direct-message channel is approved. Verify the live channel's length limit; do not assume a limit or buy an upgrade. One question only.*

### Variant 2 — email, listen-first

```text
DRAFT — NOT SENT
Subject: Fuel runway at [RECORDED SITE/CORRIDOR]

Hi [FIRST NAME],

I'm building AtlasIQ, a working prototype that shows a remote WA site how many hours of fuel it has before reserve, and what options are still open when a delivery slips. The demo uses synthetic data; we have no customers or pilots yet.

At [RECORDED SITE/CORRIDOR], when a corridor shutdown or late fuel delivery happens, what does your team have to decide first?

I'm not asking you to buy anything — I'd value 15 minutes to listen to how [RECORDED COMPANY] handles it today.

[FOUNDER NAME]
```

*Use only with an approved email address and documented channel/consent basis. No attachments, no links required, no price or pilot pitch. One question only.*

### Variant 3 — warm path / referral

```text
DRAFT — NOT SENT
Hi [FIRST NAME] — [REFERRER OR RECORDED CONNECTION] suggested I reach out about [RECORDED SITE/CORRIDOR]. AtlasIQ is a working prototype for fuel runway: how many hours of fuel a site has before reserve, and what options are left when a corridor is disrupted. Synthetic demo data only; no customers yet.

What did your team have to work out first the last time a fuel delivery slipped or a corridor shut at [RECORDED SITE/CORRIDOR]?
```

*Use only where a warm path is recorded and cleared; if there is no recorded referrer/connection, do not invent one and use Variant 1 or 2 instead. One question only.*

**Do not add** a deck, CV, attachment, links, pricing, success claims, meeting time claims, or a second question. **Do not automate** follow-ups; any reply or follow-up is a separate founder-approved action after the actual response is checked.

## 6. Exact approval Jaydeane must give before any sending

**Current status: NOT APPROVED. No sending is authorised by this packet.** Before any operator may send even one message, Jaydeane must give the following written approval (or an equivalent explicit approval that covers every item) in the private approval record and notify the operator:

> **Founder approval — AtlasIQ buyer batch 1 (preparation only until signed):**
> I approve the exact ranked list in the private-vault buyer top-20 record, version/date **[APPROVED LIST VERSION / DATE]**, and the exact first-five recipient, role/company and channel rows **[APPROVED ROWS REFERENCE]**. I approve the exact text of the first-five drafts **[APPROVED DRAFT TEXT REFERENCE / HASH]**, with every `[BRACKET]` filled only from verified recorded values.
> I confirm that the private unified suppression/history check has been completed and that no person/organisation on the list has a prior cold contact hold, decline, opt-out, bounce or unresolved cross-channel overlap; current role/contactability and the consent/legal basis for the chosen channel have been verified for each approved row.
> I authorise **[OPERATOR NAME]** to send up to **five (5) messages** on **[DATE / WINDOW]**, human-paced, one approved channel per recipient, using only the approved draft text: no attachments, no deck, no CV, no 0–100 score, no price, no results or savings claims, no automation, no bulk upload, no purchased upgrades and no follow-up messages.
> This approval covers only those exact five rows, that channel and that window. Replies, referrals, follow-ups, any later batch, any other channel and any real customer operational data require a separate approval. I understand zero messages have been sent and all other rows remain on HOLD until then.

**Checklist the founder must be able to tick before signing:**
- [ ] Exact ranked list approved (ordered names/organisations/roles match the private verified list; no invented or unverified rows).
- [ ] Exact first-five drafts approved as final text, with `[BRACKET]` placeholders replaced from recorded values and checked for one shutdown/delay question only.
- [ ] Suppression/history preflight confirmed against prior 119 sends, declines, opt-outs, bounces, LinkedIn/invitation records and cross-channel overlaps.
- [ ] Recipient/channel rows approved; one channel per recipient; human-paced; no automation or upgrade purchase.
- [ ] Honest-stage line retained: working prototype, synthetic demo data, no customers/pilots/revenue yet; no deck/CV/score/price/results promise in first touch.
- [ ] Operator, date/window and batch cap (maximum five for the first send) recorded in a private approval log; a copy of the approval reference is linked from the comms record without copying raw PII.

**This packet does not approve:** bulk sending, any message outside the exact approved rows, contacting prior-contact/declined/opt-out records, purchasing channel limits, signups, spend, deployment, real customer data handling, or quoting pilot pricing/dates in first touch. Pilot pricing/scope discussions remain Jaydeane-led and separate; see [atlasiq-pilot-offer.md](atlasiq-pilot-offer.md) for the proposed four-week offer only after discovery.

## 7. Verification and limits of this packet

- Repo docs read for this packet: `docs/agent-team/buyer-top20-readiness.md`, `docs/agent-team/atlasiq-pilot-pipeline.md`, `docs/agent-team/email-improvement-signals.md`, `docs/agent-team/atlasiq-pilot-offer.md`, `docs/agent-team/atlasiq-commercial-readiness.md`; no external sites, mailboxes, LinkedIn accounts, sending tools or provider calls were accessed.
- No lead CSVs, private-vault ranking/drafts, recipient identifiers, email addresses, phone numbers, profile URLs or raw campaign records were copied into the repo. No candidate names/companies/roles/sites/corridors were invented.
- Claims check: solo-built working prototype; synthetic demo data; no customers, pilots or revenue yet; runway view leads, score is supporting context; no measured savings, prediction, dispatch instruction or guarantee.
- This is a preparation document, not evidence of a qualified pipeline or approval. The candidate table remains empty (0 rows populated from repo evidence), all rows are on HOLD, and sending remains unauthorised.
