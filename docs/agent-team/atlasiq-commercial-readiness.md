# AtlasIQ — Commercial-Readiness Audit Plan

**Date:** 18 December 2026
**Goal:** Get AtlasIQ from solo-built prototype to something a WA mining/freight
operator can run a paid pilot on, without over-building.

## Known facts (do not re-litigate)

- Solo-built working prototype for WA mining/freight fuel-supply corridor risk.
- Core output: a runway-first view (hours of fuel left before reserve from a
  supplied reading, with deterministic options from that reading: delivery
  timing, top-up, burn curtailment; cost/feasibility not modelled — operator
  to confirm) with the 0–100 score as supporting context only.
- Intended users: site supply / logistics / fuel managers.
- Demo currently uses **synthetic data**. **No customers, no pilots yet.**
- Site: atlasiqco.com. Accelerator applications in flight; several replies
  say "too early" (Matt Macfarlane, Purpose Ventures); Bloom (Thomas Lenette
  + Brandon) offered a mentorship chat about first customers.
- Travis (Coursebox) feedback: 20 buyer calls before building more, lead with
  pain/runway not the score, replace synthetic demo with one real anonymised
  case, charge for the first pilot, find a mining-ops co-founder/adviser.

## Unknowns to verify in the repo (audit step zero)

Do not assume any of these. Check the actual codebase/vault first and record
the answer on the task board:

- [ ] Stack: language, framework, hosting, database, auth provider.
- [ ] Is there a deployed environment (not just local)? URL, uptime, backups?
- [ ] How is data entered today — manual form, CSV upload, API, hard-coded?
- [ ] Is the risk score/runway calculation documented anywhere (inputs,
      weights, assumptions)? Can it be explained to a buyer in plain English?
- [ ] Any tests? Any error logging/monitoring?
- [ ] Licence/ownership of code and any third-party data/APIs used.
- [ ] Incorporation status, ABN, business bank account, business email domain.
- [ ] What the atlasiqco.com site currently claims (check for over-claiming).

---

## Priority order

### P0 — Must-have before a pilot customer touches it

#### 1. Product (pilot-shaped, not feature-complete)
- [ ] One pilot use case defined in one sentence: one site, one corridor,
      daily fuel-runway view, 4 weeks, compared against what actually happened.
- [ ] Runway view is the hero screen; risk score is supporting detail.
- [ ] Works for a single tenant/site without manual code changes per customer.
- [ ] Basic user accounts with login; pilot users only see their own site data.
- [ ] Empty states and error states that don't embarrass you on a call.
- [ ] A visible "last updated" timestamp on every number shown.
- [ ] Assumptions shown next to outputs (burn rate, tank capacity, reserve
      level) so a fuel manager can sanity-check it in seconds.

#### 2. Data ingestion (the real product risk)
- [ ] Decide the pilot data path: manual entry form + CSV upload is enough.
      Do NOT build integrations (SAP, telemetry, fuel-card APIs) pre-pilot.
- [ ] Define the minimum data set: tank capacity, current level, daily burn,
      scheduled deliveries, reserve threshold, corridor/route status inputs.
- [ ] Validation on entry (no negative levels, no burn > capacity, date checks)
      with plain-English error messages.
- [ ] Audit trail: who entered/changed what, when. Pilots will dispute numbers.
- [ ] Export: pilot customer can download their data (CSV) at any time.
      This builds trust and covers you if they churn.
- [ ] One real anonymised case rebuilt in the demo (per Travis) — or a
      clearly-labelled realistic scenario if real data isn't available yet.
      Never present synthetic data as real.

#### 3. Security & privacy (minimum credible bar)
- [ ] HTTPS everywhere; no mixed content.
- [ ] Passwords hashed by a real auth provider/library — never roll your own.
- [ ] Secrets in environment variables / vault only; nothing in the repo.
      Check git history for leaked keys and rotate if found.
- [ ] Tenant isolation tested: user A cannot see user B's site by changing a URL.
- [ ] Backups: automated, and one restore actually tested.
- [ ] Dependency updates: no known-critical vulnerabilities (`npm audit` /
      equivalent clean or triaged).
- [ ] Privacy basics: collect only what's needed; no selling data; a short
      privacy policy on atlasiqco.com (see Legal).
- [ ] Decide data residency story: where pilot data lives (region/provider),
      because mining customers will ask.

#### 4. Legal basics (Australia)
- [ ] ABN and business structure confirmed (sole trader vs company — get
      accountant advice; accelerators/investors usually expect a company).
- [ ] Pilot agreement template (1–3 pages): scope, 4-week term, fee, data
      ownership (theirs), confidentiality, liability cap, termination, no
      guarantee of supply decisions. Get a lawyer to review once; reuse.
- [ ] Terms of use + privacy policy live on atlasiqco.com.
- [ ] Website claims audit: no implied customers, pilots, backers, or
      accuracy claims you can't support. "Prototype/pilot program" framing.
- [ ] Insurance: ask about professional indemnity / public liability quotes
      before signing a mining customer (they often require certificates).
- [ ] IP: confirm you own the code and name; check "AtlasIQ" trademark/domain
      conflicts before printing it on a pilot agreement.

#### 5. Pricing & billing
- [ ] Pilot price decided and charged (Travis: charge for the first pilot).
      Even a nominal fee filters tyre-kickers. Suggested shape to test on
      buyer calls: fixed 4-week pilot fee, credited toward annual if they convert.
- [ ] Post-pilot pricing hypothesis written down (per site per month is the
      natural unit) — labelled as hypothesis until a buyer validates it.
- [ ] Way to invoice: ABN on invoice, GST position confirmed with accountant
      (registration threshold), bank details / payment link.
- [ ] No self-serve checkout needed pre-pilot. Invoice + bank transfer is fine.

#### 6. Support & operations
- [ ] Support email on your domain (e.g. support@atlasiqco.com) that you
      actually monitor; response-time promise you can keep solo (e.g. same
      business day).
- [ ] Uptime/error alerting to your phone (free tier is fine).
- [ ] A one-page pilot runbook: onboarding steps, weekly check-in agenda,
      what "success" means, end-of-pilot report template.
- [ ] Status honesty: if it breaks during a pilot, you tell them before
      they notice.

#### 7. Demo & sales assets
- [ ] 10-minute demo script: pain first (last corridor shutdown), runway
      view second, score last. Practised out loud.
- [ ] One-pager PDF: problem, pilot offer, what's needed from them, price,
      timeline. This replaces the pitch deck for buyer conversations.
- [ ] Demo environment with realistic data that resets cleanly; never demo
      from your dev machine with real credentials visible.
- [ ] 20 buyer-call plan executed in parallel (already written:
      ~/workspace/your_files/atlasiq-20-buyer-call-plan.md). Product work
      must not cannibalise call time — calls are the critical path.

### P1 — Should-have during first pilots

- [ ] Email/SMS alert when runway drops below a threshold (the "2am" feature).
- [ ] Delivery-schedule what-if: "if this truck slips 12h, runway = X".
- [ ] Weekly PDF/email summary for the pilot sponsor (forwardable proof).
- [ ] Role levels: viewer vs editor vs admin.
- [ ] Data-entry reminders (nudge when today's tank reading is missing).
- [ ] Basic analytics on your own usage (which screens pilot users open).

### P2 — Later (explicitly not now)

- Telemetry/IoT integrations, SAP/ERP connectors, fuel-supplier APIs.
- Multi-corridor optimisation, ML forecasting, mobile app.
- Self-serve signup, Stripe billing, SSO/SAML, SOC 2.
- Multi-region hosting, formal pen test (do a basic one before enterprise,
  not before first pilot).

---

## Suggested 4-week sequence

1. **Week 1 — Verify + define.** Repo audit (unknowns above), pilot offer
   one-pager, pricing decision, buyer-call batch 1 sent.
2. **Week 2 — Pilot-proof the product.** Auth + tenant isolation, CSV/manual
   ingestion with validation, audit trail, export, backups tested.
3. **Week 3 — Trust layer.** HTTPS/secrets/dependency pass, privacy policy +
   terms + pilot agreement reviewed, support email + alerting live.
4. **Week 4 — Demo + sell.** Realistic demo case, demo script rehearsed,
   Bloom mentorship chat used for warm intros, pilot conversations pushed
   to a signed, paid start date.

## Definition of "commercial ready" for AtlasIQ

A named operator can: sign a short pilot agreement, pay an invoice, log in,
enter or upload their site's fuel data, see a runway view they trust, export
their data, and reach a human when something breaks — while Jaydeane can
explain every number on screen and restore the system from backup.
Anything beyond that is P1/P2.
