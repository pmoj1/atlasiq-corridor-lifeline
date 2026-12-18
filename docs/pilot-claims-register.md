# Pilot claims register

Review date: 18 December 2026. Scope: source/document inspection in the shared local integration checkout; not a runtime, legal, security or commercial certification. Parallel implementation may change these findings. No customer data was examined.

## Status meanings

- **Supported:** evidence supports only the bounded statement shown, not deployment or customer validation.
- **Assumed:** proposed input, target, commercial term or outcome requiring agreement/evidence.
- **Blocked:** do not make the stronger claim until the named gate is met.

Paths below are repository-relative evidence anchors. Historical reports describe their dated checkpoints; this review did not rerun their tests.

## Register

| ID | Claim and status | Evidence / permitted wording | Gate or limitation |
|---|---|---|---|
| C01 | Deterministic reserve runway — **Supported** | `corridor_lifeline/fuel_ingestion.py`, `runway`: `max(0, (fuel_level_l - reserve_l) / burn_lph)`; empty time is level/burn. “Calculated hours from the measured reading to reserve, assuming the supplied constant burn rate.” | This is not guaranteed remaining time **now**. Preserve `measured_at`; elapsed time, stock errors and changed burn matter. Reserve and empty are different thresholds. |
| C02 | Confirmed delivery extension — **Supported** | Same function: one confirmed delivery extends runway only if projected stock at arrival is strictly above reserve; capacity caps the top-up. Unconfirmed deliveries are not counted. | “Confirmed” is a supplied flag, not independent supplier verification. A delivery at/below reserve does not remove the initial breach; do not promise continuous supply. |
| C03 | All runway engines have identical semantics — **Blocked** | `corridor_lifeline/mining.py`, `calculate_continuity`, supports horizon, multiple arrivals, variable burn and optional reserve-preserving stop. `fuel_ingestion.runway` is the simpler reading calculation. `docs/pilot-mode-ui.md`, “What-if scenarios and calculation source,” uses the existing scenario API. | Reconcile reference clock, horizon, delivery and reserve-stop semantics before comparing API/UI outputs or quoting a single universal runway number. A horizon-limited null is not infinite safe runway. |
| C04 | Tenant HTTP auth exists locally — **Supported** | `corridor_lifeline/mining_server.py`, `pilot_principal`, `pilot_add_reading`, `pilot_runway`, `pilot_export` and `/api/pilot/*` handlers; `corridor_lifeline/pilot_data.py`; `corridor_lifeline/tenant_auth.py`. Local source includes session-derived tenant filters and separate pilot storage. | Source presence is not proof of working isolation. `docs/pilot-api-wiring.md` still marks verification pending. Require integrated HTTP cross-tenant, unauthenticated, tamper, CSRF, lockout and export/audit tests plus independent review on the final tree. |
| C05 | Customer-ready deployed login/ingestion/UI — **Blocked** | `docs/pilot-api-wiring.md`; `docs/pilot-portal.md`; `docs/pilot-portal-browser-qa.md`; README “Pilot-mode UI.” | The separate `/pilot` portal now has local fixture-backed browser evidence; legacy `?pilot=1` still uses synthetic scenario APIs. No deployment or real-customer-data validation follows from either path. Client-side hiding is not authorisation. Earlier “unwired” docs are checkpoint statements, not a reason to ignore newer source. |
| C06 | Synthetic operations separate from real external evidence — **Supported** | README “What the system does,” “Real feeds and their coverage,” “Genuine AI execution”; `docs/free-feed-verification.md`; `docs/pilot-mode-ui.md`, “Honest claims boundaries.” | Say “synthetic mine/fuel/financial assumptions; selected external source records and dated model receipts.” Do not describe the entire app as live site telemetry or the entire evidence set as synthetic. Timestamp and coverage gaps remain visible. |
| C07 | No demonstrated customers/pilots or endorsements — **Supported** as documented project status | README pilot boundaries; `docs/agent-team/atlasiq-pilot-offer.md`, “Where we are — honestly.” | No customer independently verified here. Keep “seeking first pilot”; do not convert research examples, accelerator conversations, upstream attribution or company disclosures into endorsements. |
| C08 | Measured savings, prediction accuracy or warning lead time — **Blocked** | `research/HISTORICAL_REPLAY_INDEX.md`; `research/historical-disruption-20261214/FINDINGS.md`; `research/sissingue-historical-audit-20261214/FINDINGS.md`; README “Historical evidence and savings checks.” | Historical avoided loss and warning lead time are unestablished. Rule score is not a calibrated closure probability. Sissingué modeled contribution is assumption-based; actual savings remain unknown. Do not sell scenario exposure/net avoidance as recovered revenue. |
| C09 | Pilot accuracy/usefulness/time targets — **Assumed** | Offer “Success criteria” proposes ±10% on 80% of shadow days and under 15 minutes input time. | These are suggested acceptance targets, not observed results. Agreement with another estimate is not ground-truth accuracy. Agree reference measurements, clock/units, reserve/delivery rules, sample days, missing-data treatment, tolerances near zero and discrepancy logging before measurement. |
| C10 | Proposed price, duration and reference rights — **Assumed** | Offer “Pricing” and four-week plan propose AUD 2,950/4,950, post-pilot pricing and 50/50 payments; expressly proposals. | Not validated willingness to pay, signed contracts or revenue. Confirm scope, GST treatment, cancellation and acceptance in writing. Case-study and reference-call permissions need separate specific approval; discount does not establish existing endorsements. |
| C11 | Public/free feeds cleared for paid pilot — **Blocked** | README “Real feeds”; `docs/platform-contracts.md`; `docs/hazard-source-verification.md`; `ATLASIQ_SOFTWARE_INVENTORY.md` source-permission caveats. | Public access is not commercial permission. Review exact feed, API service, caching, redistribution, attribution, screenshots and customer export terms. Open-Meteo free evaluation entitlement is not a configured commercial licence; VicEmergency commercial rights unresolved; BOM RSS restrictions require review. Disable uncleared sources or resolve rights before commercial/promotional use. No purchase authorised. |
| C12 | Durable storage equals recoverable service — **Blocked** | `docs/desktop-cloud-release.md`; `docs/pilot-api-wiring.md`, “Files and storage”; task board backup/history lane. Historical local backup/restore checkpoints appear in `agents/STATUS.md`. | Persistent disk/redeploy survival is not an automated backup programme. Require scheduled backups of auth/pilot/demo stores as applicable, off-host access controls, retention, restore drill, measured recovery objectives and owner/runbook. A synthetic local drill alone cannot prove production recovery. |
| C13 | Secure / production ready / compliant — **Blocked** | README “Architecture and security boundary”; `docs/pilot-api-wiring.md`, limits. Auth/Host/Origin/CSRF controls exist but are bounded prototype controls. | Require integrated review, HTTPS configuration, permissions, secret-history/dependency review, monitoring, incident handling, lifecycle controls and accepted residual risks. No SOC 2, penetration-test, privacy-compliance or enterprise-readiness certification established. |
| C14 | Confidentiality, deletion, residency and “never shared” promises — **Blocked** as unconditional promises | Offer “Risks”; API wiring storage/audit notes; `deploy/render/README.md`; historical cloud-release documentation. | Resolve processors, model access, support access, actual hosting/backup regions, retention and restoration/deletion exceptions. No evidence here of complete deletion workflow or enforceable retention schedule. A dated Singapore hosting checkpoint is not proof of every current data/backup location. |
| C15 | Website policies and current claims verified — **Blocked** | Primary target `https://atlasiqco.com`; observation below. `website/README.md` identifies local drafts and historical snapshots, not a current complete deployment. | TLS prevented current inspection. Do not repeat the task-board statement “no terms/privacy visible” as a new observation, nor infer that policies are absent or present. |

## Primary rights references for follow-up

These are provider anchors recorded in repository evidence, not a fresh legal interpretation or a claim that these pages were fetched in this review:

- Open-Meteo service/pricing: <https://open-meteo.com/en/pricing>; forecast product: <https://open-meteo.com/en/docs/ecmwf-api>.
- GDACS terms: <https://www.gdacs.org/documents/2025/GDACS_Terms_of_use_Mar_25.pdf>.
- VicEmergency terms: <https://emergency.vic.gov.au/about-this-site/terms-of-use>.
- Main Roads WA catalogue/licence: <https://catalogue.data.wa.gov.au/dataset/mrwa-webeoc-road-closures>.
- ADSB.lol API scope/limits: <https://www.adsb.lol/docs/open-data/api>.

Maintain a deployment-specific rights table for every enabled provider, including USGS, NASA EONET, GDELT, basemap/tiles and relevant upstream code/artwork. Record terms version/date, attribution, permitted use/redistribution, quotas, approver and unresolved conditions; no blanket clearance follows from this list.

## Honest pilot positioning (draft for founder review)

> AtlasIQ is a working prototype for reviewing fuel runway at one site. It calculates time to a stated minimum reserve from supplied stock, burn and delivery assumptions and lets a team compare what-if scenarios. The current demonstration uses labelled synthetic operational data; selected external context has source and freshness limits. We are seeking a first, scoped four-week shadow pilot, subject to security, data-rights and agreement gates. Proposed success measures and pricing are agreed before kickoff, not achieved results. Your operational team retains decisions and verifies inputs. AtlasIQ does not predict closures, guarantee fuel supply, issue dispatch instructions or claim measured savings.

For the existing offer, recommend (do not silently treat as accepted changes):

1. Replace “know … what to do” and “scenarios, not surprises” with “review calculated runway and compare stated scenarios.” Option feasibility, supplier lead times and decision deadlines require customer confirmation.
2. Keep weeks 2–3 in supervised shadow/assisted review until explicit safety/security acceptance. “Live use” must not imply autonomous operational authority or completed production readiness.
3. Describe ±10%/80% and effort caps only as proposed evaluation thresholds. Compare both independent measured depletion and the team's baseline where available; do not label estimate-to-estimate agreement predictive accuracy.
4. Replace absolute “used only … never shared … deleted on request” with commitments matching approved processing, subprocessors, retention and backup deletion exceptions. Email/photo submission is a proposal, not an approved secure intake channel.
5. Separate evaluation participation from optional reference/case-study consent. Small-site aggregated data can remain identifiable; review disclosure risk and require approval of exact external text.

## Pilot terms requirements (not legal drafting/certification)

Before signing, obtain appropriate professional review and written agreement on:

- Correct contracting entity and authority, tax/invoicing position, fees/payment milestones, four-week scope, inclusions/exclusions, change control, cancellation/refund/termination and no automatic rollout.
- Decision-support/shadow purpose; no supply, closure, accuracy, savings or uptime guarantee; customer retains site safety, procurement and dispatch authority. Agree support hours and downtime procedure without an unsupported SLA.
- Customer data ownership and authority to provide it; narrow processing licence; confidentiality, permitted users, processor access, source-data licences, exports, derived output rights and prohibited secondary/model-training use unless specifically agreed.
- Specific measurable acceptance method, comparison evidence, missing/stale data handling, discrepancy escalation and signed movement from shadow to assisted use.
- Hosting/backup locations, security responsibilities, incident notification process, retention/deletion and backup exceptions, offboarding export and access revocation.
- Liability allocation, insurance requirements, applicable law/disputes and legally required rights/exclusions. Do not invent a liability cap or assert Australian-law compliance without review.
- Optional publicity/reference permissions separately documented; no automatic use of name/logo/site details or operational numbers.

## Privacy notice requirements (not a claim of statutory applicability)

Map actual data flows first: website enquiries, account identifiers, session/auth audit, site readings, uploaded CSV, exports, service logs, backups, support communications and any third-party model/provider requests. Site data may be commercially sensitive even where not personal information.

The notice must accurately state operator/contact channel (to be supplied privately), collected fields, purposes, necessary vs optional information, access/processor categories, overseas storage/disclosures, cookies, retention/deletion/backup limitations, access/correction and complaint process, security description without absolutes, and effective date/change process. Assess applicable Australian privacy obligations with qualified advice rather than assuming exemption or certification. Minimise collection; do not request unrelated personal details. Do not route customer operational inputs to models by default; agree and verify any such processing separately.

## Public website observation and verification boundary

- `webfetch` GET of `https://atlasiqco.com` failed with a transport error.
- Exact read-only follow-up: `curl --head --location --max-time 30 --proto '=https' --proto-redir '=https' https://atlasiqco.com`.
- Actual result: exit **60**, `SSL: no alternative certificate subject name matches target host name 'atlasiqco.com'`.
- No `--insecure`, HTTP downgrade, credential entry, form submission or deployment was attempted. This establishes a certificate-name validation failure from this environment, not a universal outage, cause diagnosis, or absence of policies.
- Current rendered claims, fuel-runway positioning, terms/privacy routes, form behaviour and redirects beyond that failure were **not observed**. Fix/confirm authorised HTTPS hosting and recheck read-only before publishing any current-site verdict.

This lane changed documentation only. No product tests, live model requests, customer metrics, source-rights approvals or production verification were performed.
