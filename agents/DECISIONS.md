# AtlasIQ decisions

## 18 December 2026 — Isolated tenant reading prototype

Keep legacy synthetic demo and tenant fuel readings separate: `/pilot` calls
only `/api/pilot/*`, with per-user sessions and session-derived tenant filters
in separate auth/pilot SQLite stores. Neither authentication path upgrades to
the other. Preserve existing Host/Origin/CSRF controls; no demo fallback on an
expired pilot session. The legacy `?pilot=1` view remains explicitly synthetic.

Reading runway is from measured_at, not the current clock. Preserve original
timestamps while ordering observations by exact UTC instants, including unusual
accepted offsets. Reject observations over five minutes future; tolerated
clock skew is not fresh evidence. Missing and foreign record denials must have
equivalent tenant-visible audit effects. CSV rejection is atomic; repeat-import
idempotency is not offered.

Local synthetic backup/restore and scoped history scans are evidence, not
production disaster recovery or unrestricted secret clearance. Commercial
release remains blocked on privacy/contracts, rights, production security,
monitoring and encrypted offsite recovery. Founder prohibits deployment,
spending and buyer sending in this continuation. Private buyer preparation and
local-only legal drafts are excluded from Git publication.

## 13 December 2026 — Office fits the page naturally

Follow the founder's revised preference: remove manual Fit/zoom controls, agent picker, fixed-width card and nested scene scrolling. Adapt the full scene proportionally to available window dimensions automatically. Keep definite internal coordinates and the stable passive artwork to preserve native rendering; direct keyboard/click character inspection and real task-driven actors remain. This supersedes only the earlier viewport presentation, not its rendering corrections.

## 13 December 2026 — Stable passive artwork with live operational actors

Use one definite 1000 × 746.68435 logical office world with proportional Fit/zoom and contained scrolling. Compose noninteractive room/furniture into an ordinary JPEG to avoid intermittent native WebKit layered-image painting failures. Retain original source artwork/licences and a reproducible macOS generator. Keep characters, factual movement, wall branding, current boards and inspection in separate DOM components. No operational/model state is baked into the image. Native acceptance requires repeated settled reloads, not a single successful screenshot; the final candidate passed three reloads and inspector/zoom checks. Budgets and authorization remain unchanged.

## 12 December 2026 — One shell across both frontend runtimes

Use one shared navigation web component and token stylesheet rather than two visually similar headers. Shadow DOM isolates header layout from legacy and upstream office rules. Preserve the compatible React and operational runtimes, existing event hooks, backend calculations and routes. Restyle destination content using shared materials. New visible navigation delegates same-entrypoint actions to existing handlers and retains native cross-entrypoint links and browser history. Measure header height for floating mobile controls. This visual increment does not change database/model policy or require a new desktop binary.

## 12 December 2026 — Minimal presentation and attributed human answers

Prioritize the question, state and next action. Keep the virtual office as a dedicated destination, with heavy traces and source details available on request. Preserve existing operational tools through shared navigation rather than replacing their domain logic.

Store user answers separately from canonical external evidence, with stable question IDs, revision checks and durable retry identities. An unknown answer remains unknown. Changed inputs invalidate affected acceptance results. Resume only within existing case allowances; exhausted cases may start an explicit linked follow-up with copied capture timestamps, normal new-case limits and the same daily model budget. Never reset an old paid allowance or replay an uncertain model call to make the interface appear successful.

## 12 December 2026 — Bounded Chief supervision, semantic review and truthful office motion

Use a durable deterministic Chief of Staff quality loop above Atlas Prime scheduling, with eight concrete specialist executors. Keep task ownership, leases, dependencies, acceptance questions, canonical evidence IDs, review defects, revisions and stop reasons in the existing SQLite ledger. Default to three review cycles and finite task/time allowances. A gap is a waiting or human-input state; an indeterminate external attempt is not automatically replayed.

Optional semantic Chief review answers the exact founder brief and decomposes it against a bounded captured context, then an independent model Auditor checks the result. Invoke this only through the shared LiveAgents request identity and budget authority. Preserve the saved eight-attempt daily allowance, the four-request ceiling and a default 32,000-token accounting allowance. Reject unsupported IDs/claims, retain receipts before status/usage validation and stop subsequent requests after a detected overrun. No new paid live verification is claimed while the current allowance is 8/8.

Run the automatic observer over recorded terminal model outcomes, using a durable startup baseline and seen/mapping ledger. Its reviews are post-hoc and make no fresh model requests. They do not retroactively approve the original request, revalidate historical evidence or replay failed paid work. Revised current cached input requires explicit resumption after the case is paused.

Drive native character work from current leased backend tasks. A brief movement may represent a newly recorded assignment/handoff, labelled accordingly; historical selection and reconnect cannot invent present work. Disconnect stops movement. Reduced-motion preferences disable it by default; an explicit page-only control lets the founder enable office movement without changing the device setting. Retain upstream MIT/default artwork notices and exclude the restricted television skin. AtlasIQ wall branding and the operational wall display use project assets and actual state.

Expose the bounded question-coverage notice beside the acceptance matrix. Generic role checks cannot silently satisfy an unrelated free-text question. Customer operational authority, tenant security and hosted deployment remain separate work.

## 12 December 2026 — Native office as a passive command centre

Use the pinned Claude-Office native renderer and original licensed artwork with AtlasIQ's existing backend authority. Adapt only the frontend import closure; keep all operational control, model budgets, source collection and human approval in AtlasIQ. Do not run the upstream agent-control server, hooks, Electron, random simulations, audio or restricted TV skin. Read-only office telemetry and selected-run provenance share the existing gateway. Sprite working states require actual current operations; retained stale telemetry cannot continue animating work. The founder explicitly authorized installation and publication of completed work to the existing GitHub repository, including updated screenshots and detailed product documentation. Preserve remote history and never force-push.

## 12 December 2026 — Make live investigations usable while preserving bounded authority and cost

Keep the conservative authority guard unchanged and request source facts/missing fields rather than model-written authority disclaimers. Require completed provider responses at both role boundaries; retain receipts through cancellation. Save daily limits and audit events atomically and preserve failed attempts. Separate limit saving from automation toggling.

Deduplicate factual evidence rather than passage-of-time health transitions. Keep stale-data gating and display, preserve provider status/actions/original observations/geometry and selected-record meaning, and recognize24recent legacy snapshots without altering history. Current source updates can trigger bounded automatic analysis; ageing alone cannot.

Founder requested actual execution and daily-limit repair. After verified selected and automatic completions, enable automatic analysis at8live-feed attempts per UTC day with all7recorded attempts retained and no unlimited spending. The cap includes failures and is not a monetary/account-wide budget. Restart remains explicitly paused; host/cloud availability is separate. All operational actions still require human control.

## 11 December 2026 — Agent command presentation and truthful activity

Use a dedicated command workspace over read-only cached telemetry. Visually distinguish source collectors, model roles, historical executions and investigation candidates. Keep current model state independent from a selected historical success. Alive/idle workers, preflight checking, unknown attempt counts and collector retrieval timestamps cannot become fabricated model execution or all-clear signals. Preserve existing mining jobs/history and the model cap/pause policy. Dashboard creation does not authorize another paid run.

## 11 December 2026 — Connect evidence to real model execution without upgrading authority

Use bounded cache-only evidence tools, canonical IDs and balanced source sampling for manual and automatic analysis. Preserve independent source/occurrence/ingestion/retrieval times and retain the exact model tool projection. Manual requests share the existing durable attempt cap without enabling recurring paid work. Rejected analyst drafts may be reviewed in memory by the Auditor within the same four-request bound; unsupported text is not published, and final output must pass the unchanged claim guard. Model-generated text cannot upgrade source authority.

The founder approved one additional test after the first failed attempt exhausted the existing cap1. Temporarily allow2total attempts, then restore1. Both real attempts failed validation; no successful new live finding is established. The repair is offline-tested, and further paid validation remains outside the used authorization. Preserve history and counts; never retry by resetting them.

## 11 December 2026 — Free map-source connections

Use separate bounded collectors for GDACS/NASA hazard context, WA road notices, Perth-area aircraft and GDELT machine-coded event locations. Cached viewport reads never call providers. Every collection exposes retrieval times, coverage, failure/partial status and original source references. Aircraft requests reserve a durable local attempt before the call; an unreadable quota ledger blocks outbound aircraft requests until recovered.

Provider polygons remain provider polygons; point locations never become invented perimeters. Offset-free dates retain an unknown timezone. GDELT event date, ingestion and retrieval are separate, and its title is a code/location label rather than an invented article headline. Rail toggles control existing OpenFreeMap cartography only. No live rail operation, vessel position or customer fleet claim follows. Victoria warnings remain local evaluation and are excluded from public-origin map output until rights are resolved. No PostGIS, live causal exposure, cloud deployment or new paid AI run is implied.

## 10 December 2026 — Evidence-based backend audit and conservative recovery

Preserve the backend baseline and independent initial findings before repairs (`fd20f59`). Evaluate actual responsibilities rather than dependency installation; retain compatible working components while recording absent target infrastructure. The backend rubric includes all Core/Pilot target responsibilities, with only justified Later/Conditional choices excluded. It is independent of the earlier UI rubric and cannot override a broken correlated scenario or customer security gates.

Before crossing a model-provider boundary, persist an attempted marker. On post-provider storage failure, retain a completed pending result for persistence without repeating the provider call. After a crash with an attempted but unfinished record, report an indeterminate outcome and do not automatically replay that content. This deliberately favors avoiding duplicate paid work; an in-memory result may be lost across a crash, requiring human review. Unknown durable attempt counts must stay Unknown in the UI. Store only actual sanitized provider response IDs/model/usage, never fabricated receipts or costs.

Readiness validates the seven mandatory local table layouts read-only and reports incompatible schemas non-ready without migrating or altering them. It is not proof of migrations, foreign keys, optional AI readiness or successful writes. Canonical inputs remain litres, litres/hour, elapsed hours and AUD; unsupported metadata is rejected instead of silently implying conversion. Forecast retrieval age and current-hour validity are distinct from model initialization and observations. No purchases, deployment or DNS action follows from audit preparation.

## 10 December 2026 — Preserve independent audit and separate readiness gates

Preserve initial product and audit evidence before remediation; keep known failures and subsequent fixes separately reviewable. Broad category scores include missing scope and do not turn local test passes into full-product acceptance. A seeded synthetic planning path does not satisfy automatic weather-to-route/shipment causality. The current readiness is EARLY PROTOTYPE, with the complete master rubric and separate P0 checklist documented in the root compliance report.

Use a server-owned operational authority boundary and mandatory human review around model narratives. The added lexical claim guard rejects known reproductions but cannot prove arbitrary text true. General grounding remains partial. Preserve paid-call limits and historical source/receipt timestamps; no new model call or external action is implied by audit authorization.

Keep the separate original desktop destination visible as unavailable until a matching bounded local health check succeeds. Never probe localhost from a hosted origin or follow proxy/redirect paths. Retain the original features for a future shared-shell migration. UI currency preserves cents; rule 1.3 evaluates zero-time thresholds after simultaneous arrivals and capacity while zero burn keeps no depletion time.

## 10 December 2026 — Mining continuity demonstration

Founder authorized a mining-first build with a stable end-to-end synthetic demo before Tuesday15December. Retain the current Python/static UI foundation and later local native/weather fixes; the located GitHub main snapshot is older and must not overwrite them. Add an isolated mining server instead of exposing the existing unauthenticated desktop collectors to the cloud. No new service subscriptions or deployment is authorized by this implementation session.

Use deterministic fuel/financial calculations with reserve floor, delivery quantity and one fixed comparison horizon. Synthetic inputs, supplier commitments and disruption remain clearly unverified. USGS global earthquake context retains source times and cannot establish the weather incident. AI may inspect only stored assessment/evidence through bounded read-only tools, never change deterministic numbers or execute a contingency. Human approvals are self-reported planning records bound to an immutable assessment.

Founder selected a subdomain of atlasiqco.com; demo.atlasiqco.com is proposed pending exact naming and verified DNS/hosting control. Cloud preparation uses a token-gated demo behind HTTPS with persistent SQLite. Container execution, live model connection, accounts/budgets and commercial source permissions remain release prerequisites. Keep preparation artifacts local and reconcile into a reviewed Git checkout before publishing.

## D009 — Evidence-led coffee brief

Date: 13 October 2026
Basis: Founder requested preparation only for a possible late-November coffee with Craig Jones of Perseus Mining.
Decision: Use existing offline text/JSON/email drafts as the product demo, with films labelled as illustrative concepts. Treat mining workflow fit and Perseus corridor exposure as questions, and keep proposed delivery/paperwork separate from implemented capabilities.
Consequence: Reviewable local brief only; no meeting confirmation, customer claim, pilot commitment, product change or outreach. No new roadmap approval implied.

## D008 — Premium photographic Corridor Lifeline presentation

Date: 13 October 2026
Basis: Founder requested a premium animated website using supplied photography and only the Corridor Lifeline plan.
Decision: Replace the earlier local design with an editorial photographic static site, local font and responsive images. Preserve current versus proposed capability labels and sole-founder identity. Retain prior draft and original full-resolution assets outside deployment files.
Consequence: Ready-to-review local package has no CDN runtime dependency or signup backend. Live publication remains pending existing Netlify project access. Confidential planning documents are excluded from public files.

## D007 — Corridor Lifeline website and consolidated project files

Date: 13 October 2026
Basis: Founder requested that the website describe only the new Corridor Lifeline idea, show only the founder, and organise AtlasIQ files in this linked project folder.
Decision: Recover the public static website as an archival snapshot and prepare a local branded revision with Jay-deane Huni as sole founder. Use the plan for direction and the prototype README for available capabilities. Keep subscriber alerts and emergency paperwork explicitly proposed. Replace opaque waitlist submission with a transparent contact-email interest page in the draft.
Consequence: Source-backed marketing draft lives under website/draft. Existing domain is hosted by Netlify; publication needs access to its existing project and preservation of additional routes/settings. Move three loose project-root files into plans/creative groups; copy AtlasIQ-specific exported research into a clearly historical archive while preserving external originals. No corridor-product features or live data collection are activated.

## D001 — Prepare a Codex instruction kit

Date: 8 October 2026
Basis: The founder asked to get agents ready for a later start.
Decision: Save project instructions, specialist roles, a launch prompt and handoff files. Do not start development workers or provision hosting during preparation.
Reason: The existing workspace can use the kit when work starts, without introducing API infrastructure or ongoing jobs.

## D002 — Start with the existing prototype

Date: 8 October 2026
Status: Proposed implementation direction.
Decision: Build on Corridor Lifeline and preserve evidence and data-gap handling. First proposed feature is a local dashboard; revisit priorities when the founder starts.

## Future decision template

Date / decision / user instruction or evidence / alternatives / consequence / status.

## D003 — Agent preparation only

Date: 8 October 2026
Basis: Founder clarified “dont start building the business just build the agents”.
Decision: Stop product-development specialists, remove partial dashboard from product code, and revise launch instructions so start/continue prepares agents only. All product backlog tasks remain pending until explicitly requested.

## D004 — Local concept-film production

Date: 11 October 2026
Basis: Founder explicitly requested the pasted 15-second explainer and supplied atlasiqco.com as the branding source.
Decision: Produce a local vector-led motion project and three MP4 variants, retaining Concept preview, In development and human-review labels. Preserve the logo's original website CSS shape and wordmark; use a disclosed Australian synthetic voice and original procedural sound.
Consequence: Editable delivery uses HTML, SVG, Python and separate WAV stems. Product features shown are a concept, not implemented product claims. No product development or publication was authorized or performed.


## D005 — Extend the concept film to a cinematic 30-second story

Date: 11 October 2026
Basis: Founder explicitly requested a master prompt followed by a premium 30-second revision with realistic voice and photographic/anamorphic motion.
Decision: Retain AtlasIQ branding and concept/review integrity, replace the first narrator with Australian neural speech, and combine generated photographic assets with independent vehicle movement, camera/atmosphere and designed interface animation. Save as a sibling project so the 15-second version remains available.
Consequence: The delivery is a locally editable HTML/Python composition with separate assets and audio stems. It uses image-based photographic animation; full generated live-action shots would require a connected video service. Runway was suggested but authentication was not completed. No external publication or purchase was made.


## D006 — One-minute human-centred concept story

Date: 11 October 2026
Basis: Founder extended the requested film to one minute and prioritised cinematic realism and storytelling.
Decision: Centre the film on a fictional dispatcher and one shipment, using consistent generated photographic references and physically placed screen/document graphics. Keep the preparation outcome open; do not invent a successful arrival or guaranteed disruption prediction. Retain all prior versions.
Consequence: Deliver three exactly 60-second local MP4s and editable HTML/Python source. Available production uses still-image compositing, camera motion and atmosphere, with disclosed synthetic narration; it does not meet a fully animated live-action performance standard. No authenticated video-generation service was available or used.


## 22 October 2026 — Closure-review implementation
- Explicit founder authorisation activates a separate closure application; existing corridor features remain intact.
- Use original AtlasIQ palette/assets with Apple-inspired translucent rounded responsive surfaces.
- Deterministic Decimal calculations own amounts; optional OpenAI drafts explanations only. Founder selected OpenAI and local key entry.
- Public historical worksheet plus labelled invented scenario support demonstration; no current-company error or validated engineering claim.
- CSV contract is the implemented import boundary. Browser annotations are not formal company approvals. Local-only service; no hosting deployment authorised.


## 23 October 2026 — Trustworthy workbook intake
Implement local deterministic XLSX inspection and explicit mapping before broader AI ingestion. Blocking checks prevent plausible-looking partial totals. Retain exact cell/value/formula lineage and content fingerprint. User must confirm currency/basis and exclusion scope; no inferred conversions, approvals or engineering claims. File provenance changes alone are not financial findings. Public and constructed workbooks verify mechanics, not customer-value validation.

## 23 October 2026 — Corridor continuation
Current explicit build request activates local A01 implementation. Selected first saved corridor backlog item: read-only dashboard over existing output, with 60-minute configurable result-age policy and historical-demo notices. Other corridor backlog items remain proposed. Dashboard uses loopback port8770 to avoid the closure-review application.

## 25 October 2026 — Local corridor location workspace
Authorised system build uses existing dependency-free Python stack. Location screening uses explicitly approximate locality coordinates, finite spherical segments and an illustrative50km buffer. Route-source references support network context only. A location hit never changes operational rail status or marks a location monitored. Device position is requested only by an explicit button and not saved in assessment history. Source collection is an explicit local action against fixed server config; one worker, origin/token protection. History stores max1,000 distinct full assessment payloads per output folder with SQLite transactions. Assessment and draft publication remains individually atomic, not a multi-file transaction. Existing CLI polling remains optional; no hosted schedule, external alert delivery or model prediction inferred from founder's broad build request.

7 November 2026: Open the local workspace on the notice desk. Use public upstream sources only. Treat rail news as review material and preserve the separate operator verification workflow.

8 November: retain the ink/amber identity. Prioritise the notice queue above source diagnostics; keep the source-health count visible and details expandable. Navigation links identify each workspace section.

8 November 2026 — Notice Desk coordinate screening uses a pinned through route extracted from national freight rail layer 6, starting at Forrestfield freight terminal. Keep the research snapshot and original town reference for reproducible historical comparison. The 50 km buffer is a proximity filter. DEA satellite detections are contextual evidence and do not alter the operational score.

9 November 2026 — Use direct JMA and Open-Meteo public feeds for the local weather workspace. The AIFS model predicts weather; the weather-watch layer uses explicit thresholds, separate from verified operator status.

National satellite footprint and state/territory forecast sampling are separate from regional rail and notice coverage. DEA annual site composites retain their observation year.

9 November 2026 — First road pilot uses a verified Wilson Street section, an adjacent Port Hedland forecast point, continuous local checks and internal permit preparation. JMA imagery is contextual. Road closure and permit eligibility require independent confirmation.

Use forecast rain/wind thresholds for permit preparation and retain image brightness as separate satellite evidence. Applicant and authority verification remain manual.

## 8 December 2026 — Local macOS wrapper
Use Cocoa/WKWebView around the existing loopback dashboard for the first macOS build, retaining existing source semantics. Bundle records the local project path and reuses its launcher. This avoids duplicating the dashboard but requires the original project/runtime; standalone packaging and notarization are not implemented. Native launch must be verified before release readiness is claimed.

## 9 December 2026 — Native startup recovery
Keep the existing local-service contract. Use asynchronous launcher execution with bounded diagnostics, timeout/cancellation and a native retry screen; constrain WebKit to the full window. Verify normal launch through the desktop app launcher: restricted command-runner Cocoa registration aborts before application code and cannot establish user-facing launch failure. Successful local native launch does not imply standalone distribution readiness.

9 December 2026 — Do not gate native dashboard visibility on full page completion. Reveal at commit, preserve committed content on later failures and ignore canceled navigation callbacks. Read immutable UI files before reporting service readiness; keep assessment data dynamically read. Restart only a listener identified as this project's dashboard when upgrading the local service. Record observed cold delays without asserting an unproven filesystem/WebKit cause.

## 9 December 2026 — Analyst workstation presentation
Founder requested implementation of the generated dense weather workstation direction. Retain direct Himawari observations, the pinned rail reference and ECMWF AIFS point forecasts, with actual linked map/time controls. Expand point sampling to the five existing corridor references absent from the national list (17 localities total), without inventing continuous fields, radar, ensembles, pressure contours or operator verification. Preserve unavailable optional measurements and distinguish hourly interpolation, forecast validity, observation and request timestamps. Commercial API licensing remains unconfigured. Changes stay local; no publication authorized.


## 10 December 2026 — GitHub is the source authority

Founder directed: “get files always from github repo”. Use the authenticated repository https://github.com/pmoj1/atlasiq-corridor-lifeline for source acquisition and updates. Work on feature/master-platform-live-agents, based on verified origin/main aae224dacc5b5cfa67cbebef45852729c6905bf2, in an off-iCloud checkout. Preserve the newer unpublished AtlasIQ implementation through one documented reconciliation; do not silently replace it with the older November remote. Separate closure-review application, credentials, outputs and caches are excluded. Keep runtime data and model credentials outside source control. Fetch and inspect remote changes before integrating; never discard founder changes or push/publish without authorization.


## 10 December 2026 — Master UI directive integration

The newly supplied UI Redesign now governs alongside Build/Technology. Apply exact Atlas tokens, preserve original capabilities and integrate live/synthetic evidence without replacing the working engine. Retain compatible static frontend for this increment while adding real self-hosted MapLibre, local reference geography, backend-only graph edges, immutable provenance and shared record selection. See ADR0002 for limitations and migration targets. All engine financial results use canonical-input accounting/cents; headline excludes partial cost models, and briefings retain exclusions. Keep the automatic model cap1 and restart-disabled policy. Publication, Docker/TLS/customer isolation and complete enterprise acceptance remain outstanding.

## 10 December 2026 — Scheduled interventions and sensitivity

Keep deterministic sensitivity read-only and bound it to an exact saved assessment/horizon; each cell uses the existing inventory and cent-accounting engine. Invalid adjusted assumptions remain null/error rather than clipping into a valid scenario. No probability or model execution is inferred. Use existing UI/backend rather than adding dependencies while demo stability and storage remain constrained.

Scalar contingency interventions explicitly replace their relevant baseline schedule; explicit option arrays remain authoritative. The UI requires a replacement toggle and the output carries effects. This avoids silently ignored ETA/rate edits or inadvertently discarding inherited schedules. Rule version1.2 identifies this interpretation. Planning confirmation remains an assumption, not verified supply.

## 10 December 2026 — Durable workflow compatibility foundation

The autonomous directive explicitly phases implementation. Retain existing SQLite/Python/static-shell capabilities while adding genuine persisted workflow execution, approvals and event replay. Restrict the first node registry to deterministic safe-to-replay local handlers; do not label them model agents or install unused target-stack services. Separate the worker process from MiningService so scheduler startup cannot interrupt investigation jobs. Fixed-interval activation applies only to the latest published version and is rechecked inside the enqueue transaction. Production identity, PostgreSQL/Celery delivery, LangGraph investigations and Mac-off hosting remain distinct release gates.

## 10 December 2026 — Use the specified geospatial software

The founder rejected treating temporary compatible substitutes as fulfillment of the named stack. Use actual MapLibre+deck.gl+Turf for the map. Current MapLibre6 integration uses the compatible deck MapLibreOverlay, with every Luma transitive dependency pinned to9.4.3 after a browser-discovered duplicate-version failure. Use the documented OpenFreeMap public commercial-capable service with visible attribution and an offline coarse fallback; no basemap account or purchase was required. Keep current SQLite display records until a real PostGIS service exists; never label viewport culling as authoritative exposure. The founder confirmed no existing database. Broader target-stack changes remain open rather than being silently waived by compatibility ADRs.

## 10 December 2026 — Stable controls and bounded global coverage

Retain keyed layer controls across cached refreshes and portal the source drawer outside map-panel clipping. Geographic navigation is independent of fictional operational scope and persists a chosen region. Keep global map geometry and basemap detail separate from source coverage. Persistent canonical USGS records supersede older legacy copies; small operational/forecast layers receive display capacity before dense catalogue events. Public-source collection is fixed-host, bounded, cached, explicitly scheduled by --monitor and separate from model analysis. Australian reference forecasts and OSM cartography do not establish customer telemetry, official hazard polygons or ASGS boundaries.

## 12 December 2026 — Keep model scenario interpretation qualitative

Independent adversarial review demonstrated that natural-language unit matching could accept inventory as financial exposure, a rate as a duration, scaled amounts and signed variants. Remove that matcher. Exact numeric results belong to the existing typed deterministic calculation artifacts; synthetic Chief model prose must be qualitative and its schema rejects numeric prose. Preserve failed real attempts and their receipts. Paid semantic coverage must include the original brief and cannot inherit a different generic role question. Refreshed inputs require a fresh bounded semantic case rather than silently applying a historical model answer.

## 12 December 2026 — Distribute a cloud client through GitHub

The founder explicitly selected a cloud backend so agents continue while the Mac is off and approved approximatelyUS$7.25/month before tax for Render compute plus1GB persistent storage. GitHub owns source/build/download distribution; the Python runtime requires separate compute. Keep the existing single-workspace SQLite architecture on one persistent host rather than rebuilding it for static GitHub Pages. The native client contains no model key, access token or operational database and validates the configured HTTPS origin. Public installer trust remains blocked by the missing Developer ID/notarization identity; label the ad-hoc-signed DMGs as development previews. No app/OS certificate or Gatekeeper protections are disabled. Model credentials must be configured privately on the cloud host, separately from the user's local Mac key.


## 12 December 2026 — Office rendering compatibility boundary

Keep the existing real telemetry/character renderer and percentage stage positions. Use a 1508:1126 ratio spacer and a decoded same-origin JPEG canvas with the original image fallback to avoid reliance on automatic replaced-image sizing. Preserve accessible image naming. Native WebKit repeat rendering still intermittently drops background/furniture layers; browser checks pass. Record this as unresolved rather than treating one successful native frame as acceptance. No OS security changes or backend/model-budget changes were made.

## 14 December 2026 — Sissingué replay evidence boundaries
- Report covers July–September2023; no exact September incident timestamp inferred.
- Preserve Australia workspace defaults; expose an optional replay through shared More navigation.
- Existing hourly forecast watch cannot be applied to daily reanalysis. Use a visibly assumed60mm/3step-or-day example without tuning.
- Separate simulated decisions from NASA POWER regional historical reconstruction. Retrospective availability unknown, all source records ineligible for a contemporaneous-warning claim.
- Retain disagreement between regional and company site totals, unknown asset geometry, unknown alternatives and null savings. No invented route.
- Company results are terminal context, excluded from alert rules. Publication was initially deferred; the founder subsequently explicitly requested GitHub publication to show the replay in the app.

## 14 December 2026 — Model the operating decision's monetary value
- Lead with potential quarterly contribution from prepositioning suitable higher-grade feed, rather than a rainfall chart. Remove personal meeting/data-request copy from product.
- Hold milled tonnes constant: substitute grade, not extra throughput. Use verified Q3 grade/recovery/price; prior-quarter blend grade is only a proxy. Cap comparison at actual milled tonnes and quarter-on-quarter production difference.
- Deduct only incremental royalty, logistics, preparation and allocated software costs. No AISC-as-marginal-cost and no addition of the US$3m notional cashflow swing. Preserve negative cases.
- Default costs/ore quantity/availability are explicit editable assumptions. Additional gold is assumed sold in-quarter; value brought forward is distinct from permanent savings. Historical benefit remains unproven.
- Keep rainfall evidence separate and optional. Financial assumptions must never generate a historical weather alert.


## 14 December 2026 — Historical test evidence boundary
Use the existing configurable corridor warning path for a narrow offline Veronica replay. Preserve shipped age limits; distinguish source issue time from unproven online availability. The main conservative run remains UNKNOWN; the fresh WATCH is conditional. Never load later outcomes, observed rainfall or fictional mine data into historical inputs. Research artifacts only; no product or cloud change. See research/historical-disruption-20261214/FINDINGS.md.


## 14 December 2026 — Sissingué audit and savings claims
Preserve current main’s existing Sissingué financial feature. Treat post-event company results and retrospective regional rainfall separately from as-of inputs. Keep actual savings null; scenario contribution is not proven avoided loss or lifetime savings. Do not repurpose Australian road/rail adapters as verified Ivorian routes. Publish research-only delta on current main, excluding third-party full snapshots and unrelated local work.


## 14 December 2026 — Presentation boundary for historical cases
Use one backend-fed guide with realfacts, recordedtest and assumedvalue in separate steps. Preserve originalcalculator, expose downside, keepunknowns visible. Bundle exactlyfourimmutable research summaries underapplication source so the existing cloud/mining image includes evidence without shippingresearchdatabases. No autonomous investigation or externalaction on viewing.
