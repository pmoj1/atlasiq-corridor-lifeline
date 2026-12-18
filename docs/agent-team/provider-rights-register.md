# Provider rights register — 18 December 2026

Wave 2 lane W2-D deliverable. This is an **evidence and status register**, not legal advice, not a licence grant and not a commercial clearance. It records what each enabled data/map/model dependency actually fetches or displays in this checkout, what attribution the current code renders, and what still needs written review before any paid pilot or customer data flows. Nothing here was purchased, negotiated or approved.

Scope reviewed: local repository inspection in the shared integration checkout (`atlasiq-loop`) on 18 December 2026, plus the read-only website checks recorded in `docs/agent-team/claims-continuation.md` (Wave 2 section). No provider terms pages were fetched online in this session; only repository-stored evidence and the locally saved GDACS terms PDF were read. No customer data, credentials or live provider requests were used.

## Status legend

| Status | Meaning in this register |
|---|---|
| **Cleared** | Only where a licence text or recorded permission is present in the repository for the actual use described and its conditions are met by retained notices. Still an owner/approver sign-off item. |
| **Needs review** | No permission or condition has been recorded for paid/commercial use. Do not describe as cleared; treat exports as blocked pending review. |
| **Blocked** | Recorded terms or access mode conflict with paid/commercial use, or make it unapproved until changed, purchased or disabled. |
| **Not applicable** | No third-party rights attach to the item in scope. |

Approver placeholder for every row is **[APPROVER: founder — to complete; no approver recorded]** unless a row states otherwise. No row has been signed off.

## Summary matrix

| # | Provider / dependency | What is fetched or displayed | Current access mode | Commercial-use status | Short gate |
|---|---|---|---|---|---|
| 1 | USGS | M2.5+ 7-day global earthquake GeoJSON; earthquake context layer/evidence | Anonymous public HTTPS feed | **Needs review** | Attribution wording/exceptions not confirmed or approved |
| 2 | GDACS | FL/WF/TC static GeoJSON + at most one per-event flood geometry; hazard polygons/points | Anonymous public HTTPS feeds | **Needs review** | Terms (Mar 2025) saved but not interpreted; acknowledgement and redistribution unapproved |
| 3 | NASA EONET | Open events (30 days, max 100) curated points/polygons | Anonymous public HTTPS API | **Needs review** | Attribution/redistribution not recorded; source terms page linked only in code |
| 4 | Open-Meteo | ECMWF AIFS point forecasts (4 illustrative West African + 17 Australian reference points) and legacy weather requests | Anonymous public `api.open-meteo.com` free endpoint | **Blocked** | Free endpoint recorded as evaluation/non-commercial; commercial API licence not configured |
| 5 | Main Roads WA | WebEOC road closures ArcGIS layer (max 100 WA road notices) | Anonymous public ArcGIS REST/GeoJSON | **Needs review** | CC BY 4.0 attribution present; licence applicability/conditions not approved |
| 6 | ADSB.lol | Perth-centred 250 NM aircraft positions; 1,000 feature cap; 400-attempt local rolling budget | Anonymous public API (documented 500 req/day/IP) | **Needs review** | ODbL 1.0 share-alike for exports/derived databases unresolved |
| 7 | GDELT Project | Latest Events 2.0 export manifest + one export ZIP; metadata/locations only | Anonymous public HTTPS files | **Needs review** | Terms not fetched or interpreted; metadata redistribution/export unapproved |
| 8 | OpenFreeMap / OpenMapTiles / OpenStreetMap | Vector basemap style `tiles.openfreemap.org/styles/dark`, tiles for global streets/rail cartography | Anonymous public instance, no key; Natural Earth offline fallback | **Needs review** | Repo record says commercial display allowed with attribution and no SLA; no approver; derived-database/export use unresolved |
| 9 | VicEmergency | Public warning GeoJSON fetched on every hazard refresh; cached; display excluded when `ATLASIQ_PUBLIC_ORIGIN` is set | Anonymous public endpoint, but terms restrict commercial reproduction | **Blocked** | Active fetch continues; written permission required or source disabled |
| 10 | OpenAI model path | Responses API requests for optional investigation/Chief/Auditor/pilot analysis | Account API key from environment; `store:false`; off by default | **Needs review** | Current API terms version/retention/residency not recorded; no customer inputs approved |
| 11 | Upstream code, fonts, artwork | Claude-Office adapted components/artwork, Space Grotesk font, MapLibre, deck.gl/luma/loaders/Turf, Natural Earth geometry | Vendored/self-hosted with licence files | **Cleared** (notices retained) for listed MIT/OFL/BSD/Apache/ISC/0BSD and Natural Earth public domain; **Needs review** for website photography | Keep notices with redistributions; confirm photo licences |
| 12 | Preserved desk addendum: BOM warnings, JMA Himawari imagery, ARTC news | BOM WA/SA XML warnings, JMA Band 13 tiles, ARTC public feed | Anonymous public endpoints | **Needs review**; BOM recorded as personal/non-commercial — **Blocked** for commercial use as-is | Legacy desk only; review or disable before paid pilot |

## Detailed register

### 1. USGS — earthquake catalogue

| Field | Record |
|---|---|
| What is fetched / displayed | Fixed feed `https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_week.geojson` (worldwide M2.5+, past 7 days). Displayed as the `events`/earthquake context layer and cached source records, and as evidence in investigations. No mine-impact, flood or closure inference. |
| Current access mode | Anonymous public HTTPS feed, no key or account. Bounded fetch in the application process. |
| Attribution shown | Per-record `source: "USGS earthquake catalogue"` / `source_url` (fallback `https://earthquake.usgs.gov/earthquakes/map/`) shown in record/source details. **Not** in the persistent MapLibre attribution control string observed in `mining-map.mjs`. |
| Terms version / date | Not recorded in the repository. Local inventory notes "USGS attribution and exceptions still apply" (`ATLASIQ_SOFTWARE_INVENTORY.md`, “Versions, security and licensing boundaries”). |
| Caching / redistribution / customer-export implication | Feed records are cached in application JSON/SQLite state and can be included in evidence snapshots, briefings and exports with their original URLs and retrieval times. No bulk redistribution product exists; exported customer reports could still reproduce USGS content. |
| Commercial-use status | **Needs review** |
| Evidence | `corridor_lifeline/context.py` (`USGS_URL`), `corridor_lifeline/global_intelligence.py` (`USGS_URL`, `source_id: usgs-global`), `ATLASIQ_SOFTWARE_INVENTORY.md` line “Open-Meteo's free endpoint…”. Official policy page not fetched this session. |
| Approver | [APPROVER: founder — to complete] |
| Required action before paid pilot | Confirm and record current USGS attribution/no-endorsement conditions for commercial display and report reproduction; add USGS credit to persistent map attribution if required; record approver and date. |

### 2. GDACS — flood, wildfire and cyclone feeds

| Field | Record |
|---|---|
| What is fetched / displayed | Fixed feeds `https://www.gdacs.org/xml/gdacsFL.geojson` (floods), `gdacsWF.geojson` (fires), `gdacsTC.geojson` (cyclones), plus at most one per-event geometry request per refresh of the form `https://www.gdacs.org/gdacsapi/api/polygons/getgeometry?eventtype=FL&eventid=…&episodeid=…`. Returns provider polygons/points displayed as `floods`, `fires`, `cyclones` layers; a failed or partial flood geometry refresh retains prior geometry as stale. |
| Current access mode | Anonymous public HTTPS feeds. |
| Attribution shown | Per-feature `attribution: "Global Disaster Awareness and Coordination System, GDACS"` with `terms_url`; persistent map attribution control includes a `GDACS` link. Acknowledgement wording required by the GDACS API quickstart is recorded in `docs/hazard-source-verification.md`, but the exact acknowledgement sentence is not verified here. |
| Terms version / date | **GDACS Terms of use (March 2025)**; PDF copy saved at `artifacts/hazards/review/gdacs-terms.pdf` (downloaded in the earlier source review). Local extraction on 18 Dec 2026 reads title “GDACS multi-hazard early warning system – Terms of use (March 2025)”; the visible clauses are disclaimers, “as is” warranties, no-endorsement and non-substitution of official alerts. The full PDF was not legally interpreted. |
| Caching / redistribution / customer-export implication | Raw and parsed feeds cached in `hazard-intelligence.json` with retrieval times; features can appear in map displays, cached API responses and report/export output with provider attribution. Whether provider geometry may be redistributed to paying customers is unresolved. |
| Commercial-use status | **Needs review** (treat paid-pilot use as blocked until review is recorded) |
| Evidence | `corridor_lifeline/hazard_intelligence.py` (`GDACS_BASE`, `TERMS`, `FEEDS`, attribution/terms_url), `artifacts/hazards/review/gdacs-terms.pdf`, `docs/hazard-source-verification.md` (“Official quickstart … requires GDACS acknowledgement”). |
| Approver | [APPROVER: founder — to complete] |
| Required action before paid pilot | Complete a written review of the March 2025 terms and quickstart acknowledgement; confirm required credit wording and whether geometry may be shown in customer-facing maps/reports; record approver/date or disable flood/fire/cyclone layers. |

### 3. NASA EONET — curated event context

| Field | Record |
|---|---|
| What is fetched / displayed | Fixed request `https://eonet.gsfc.nasa.gov/api/v3/events?status=open&days=30&limit=100`. Latest supplied Point/Polygon per open event displayed as curated points/areas; unsupported or ambiguous categories excluded; source warning retained where wildfires may include prescribed fires. |
| Current access mode | Anonymous public HTTPS API, no key (FIRMS, which needs a key, is **not** connected). |
| Attribution shown | Per-feature `attribution: "NASA EONET and linked original providers"`, `terms_url: https://eonet.gsfc.nasa.gov/docs/v3`, provider references retained; persistent map attribution control includes a `NASA EONET` link. |
| Terms version / date | Not recorded in the repository; documentation URL recorded in code only, not fetched or read in this session. |
| Caching / redistribution / customer-export implication | Cached in `hazard-intelligence.json` with retrieval times and included in cached API/map responses and potential report exports with attribution and provider references. Redistribution conditions not recorded. |
| Commercial-use status | **Needs review** |
| Evidence | `corridor_lifeline/hazard_intelligence.py` (`EONET_URL`, EONET attribution/terms_url/notice), `docs/hazard-source-verification.md` (“NASA EONET integration review — 11 December 2026”). |
| Approver | [APPROVER: founder — to complete] |
| Required action before paid pilot | Read and record the current EONET v3 documentation/data-use terms, required credit wording and any redistribution limits; confirm the retained attribution wording satisfies them; record approver/date. |

### 4. Open-Meteo — forecast services (main app, monitor, road watch, legacy desk)

| Field | Record |
|---|---|
| What is fetched / displayed | Primary: `https://api.open-meteo.com/v1/forecast` requests for (a) four illustrative West African demo points (model `model_run_at` null), (b) 17 configured Australian reference localities, (c) pilot road-watch point forecasts, (d) legacy weather workspace. Displays hourly rain/wind/temperature with model name, request URL, fetch time and valid time. |
| Current access mode | Anonymous public `api.open-meteo.com` free endpoint, no key. Repository state explicitly records: `service_use: "Evaluation prototype; commercial API licence not configured"` (`mining_monitor.py`, `weather.py`). |
| Attribution shown | Per-record and source inspector text “ECMWF AIFS via Open-Meteo” and `source_url` to Open-Meteo docs; report/road-watch text cites “via Open-Meteo”. Persistent map attribution control does not list Open-Meteo. Data licence attribution wording (e.g. CC BY) is not rendered as a standalone credit line. |
| Terms version / date | Not recorded. Repo inventory records the free endpoint as evaluation/non-commercial; commercial entitlement was not established (`ATLASIQ_SOFTWARE_INVENTORY.md`). Official commercial pricing/terms not fetched this session. |
| Caching / redistribution / customer-export implication | Forecast snapshots are persisted in monitor/weather JSON and appear in cached geospatial responses, reports, briefings, road-watch drafts and exports with request URLs and timestamps. Redistribution of forecast values to customers requires a commercial plan; none is configured or purchased. |
| Commercial-use status | **Blocked** |
| Evidence | `corridor_lifeline/weather.py` (`SOURCE`, `service_use`), `corridor_lifeline/mining_monitor.py` (`request_url`, `service_use`), `corridor_lifeline/roadwatch.py`, `docs/platform-contracts.md` (Open-Meteo source row), `ATLASIQ_SOFTWARE_INVENTORY.md`. Primary commercial terms: <https://open-meteo.com/en/pricing> (reference recorded in `docs/pilot-claims-register.md`, not fetched this session). |
| Approver | [APPROVER: founder — to complete] |
| Required action before paid pilot | Either obtain an appropriate commercial Open-Meteo API subscription and record plan/terms/date, or disable every Open-Meteo call path (mining monitor, Australian forecasts, road watch, legacy weather desk) and all cached forecast displays for the paid pilot. Add required attribution wording once plan terms are confirmed. |

### 5. Main Roads Western Australia — road closure notices

| Field | Record |
|---|---|
| What is fetched / displayed | Fixed ArcGIS query `https://services2.arcgis.com/cHGEnmsJ165IBJRM/arcgis/rest/services/WebEoc_RoadClosures/FeatureServer/4/query?...&resultRecordCount=100` (WA WebEOC road closures layer). Displayed as `roads` line geometry with road, region, closure/incident type, traffic impact, raw provider date strings and `SeeMoreUrl`. WA only; not rail or nationwide road coverage. |
| Current access mode | Anonymous public ArcGIS REST/GeoJSON; no key. Redirects restricted to `services2.arcgis.com`. |
| Attribution shown | Per-feature `attribution: "Main Roads Western Australia, CC BY 4.0"`, `license: "CC BY 4.0"`; persistent map attribution control includes “Main Roads WA CC BY”. |
| Terms version / date | CC BY 4.0 recorded in code and catalogue link <https://catalogue.data.wa.gov.au/dataset/mrwa-webeoc-road-closures> (recorded in `docs/hazard-source-verification.md`; not fetched this session). No dataset version/date recorded. |
| Caching / redistribution / customer-export implication | Road notices cached in `open-operations.json` with retrieval time and raw provider dates; displayed on map and included in cached geospatial API responses and potential report exports with attribution. CC BY 4.0 permits commercial reuse with attribution and indication of changes; the provider's dataset-specific terms were not reviewed. |
| Commercial-use status | **Needs review** |
| Evidence | `corridor_lifeline/open_operations.py` (`ROADS_URL`, `parse_roads`, attribution/license), `docs/hazard-source-verification.md` (“Main Roads official catalogue and CC BY4.0”). |
| Approver | [APPROVER: founder — to complete] |
| Required action before paid pilot | Confirm CC BY 4.0 applies to the WebEOC RoadClosures layer and record required attribution text and modification statement for maps/reports and any customer export; confirm no dataset-specific restrictions; record approver/date. |

### 6. ADSB.lol — Perth-area aircraft positions

| Field | Record |
|---|---|
| What is fetched / displayed | Fixed request `https://api.adsb.lol/v2/lat/-31.95/lon/115.86/dist/250` (250 NM around Perth); up to 1000 features cached; last receiver-reported positions with age/staleness (stale beyond 120 s); no interpolation. |
| Current access mode | Anonymous public API; documented free tier 500 requests/day/IP. Local durable rolling budget is 400 attempts including failures; corrupt quota state fails closed requiring operator recovery. |
| Attribution shown | Per-feature `attribution: "ADSB.lol contributors, ODbL 1.0"`, `license: "ODbL 1.0"`; persistent map attribution control includes “ADSB.lol ODbL” link. |
| Terms version / date | ODbL 1.0 recorded in code; ADSB.lol API docs URL recorded in `docs/hazard-source-verification.md` (<https://www.adsb.lol/docs/open-data/api>); not fetched this session. No recorded effective date. |
| Caching / redistribution / customer-export implication | Positions cached in `open-operations.json` and displayed/exportable with attribution. ODbL 1.0 can impose share-alike obligations on derivative databases and substantial extractions; whether customer exports or cached datasets trigger this is unresolved. Display-only attribution present; bulk/offline extraction not established. |
| Commercial-use status | **Needs review** |
| Evidence | `corridor_lifeline/open_operations.py` (`AIRCRAFT_URL`, `AIRCRAFT_BUDGET`, attribution/license/gaps), `docs/hazard-source-verification.md` (ADSB.lol rows), `docs/free-feed-verification.md` (ODbL notice). |
| Approver | [APPROVER: founder — to complete] |
| Required action before paid pilot | Review ADSB.lol current API terms and ODbL 1.0 obligations for display, caching and any customer export of aircraft positions; confirm attribution wording; either approve restricted display-only use with exports excluded or disable the aircraft layer; record approver/date. |

### 7. GDELT Project — machine-coded event metadata

| Field | Record |
|---|---|
| What is fetched / displayed | Fixed manifest `https://data.gdeltproject.org/gdeltv2/lastupdate.txt` and the single latest Events 2.0 export ZIP it names (bounded 2 MB compressed / 8 MB decoded, 500 features, 3000 rows). Displays machine-coded event labels, ActionGeo point, coded event date, batch ingestion UTC and original article URL as a reference. No article content is downloaded and titles are not article headlines. |
| Current access mode | Anonymous public HTTPS files, no key. |
| Attribution shown | Per-feature `attribution: "GDELT Project"`, `terms_url: https://gdeltproject.org/about.html`; source details in record inspector. Persistent map attribution control does not list GDELT. |
| Terms version / date | Not recorded; GDELT about/terms URL appears only as data in code. Not fetched or read in this session. |
| Caching / redistribution / customer-export implication | Metadata cached in `news-intelligence.json` with batch stamp/MD5 and retrieval times; article URLs are references only. Whether this metadata may be redistributed or exported to customers is not recorded. |
| Commercial-use status | **Needs review** |
| Evidence | `corridor_lifeline/news_intelligence.py` (`MANIFEST_URL`, `CODEBOOK_URL`, attribution/terms_url), `docs/free-feed-verification.md`, `docs/hazard-source-verification.md` (“GDELT Events export and recorded NASA replay — 11 December 2026”). |
| Approver | [APPROVER: founder — to complete] |
| Required action before paid pilot | Read and record GDELT's current terms for commercial display/redistribution of event metadata; add credit to persistent attribution if required; confirm no article-content reproduction occurs; record approver/date. |

### 8. OpenFreeMap / OpenMapTiles / OpenStreetMap — vector basemap

| Field | Record |
|---|---|
| What is fetched / displayed | Fixed style `https://tiles.openfreemap.org/styles/dark` fetched directly by the browser (CSP `connect-src`/`img-src` allowlist) and rendered by self-hosted MapLibre GL JS 6.21.0; provides global detailed streets and rail cartography. A 10 s style deadline falls back to the bundled Natural Earth 1:110m country geometry. Viewport/caps only; basemap rail lines are reference cartography, not operating status. |
| Current access mode | Public OpenFreeMap instance, no registration, no API key; no guaranteed SLA. |
| Attribution shown | Persistent map attribution switches to “OpenFreeMap · © OpenMapTiles · © OpenStreetMap contributors” when the vector basemap loads (`mining-map.mjs`); fallback shows “Natural Earth public domain”. Service layer list labels the source “OpenFreeMap / OpenStreetMap”. |
| Terms version / date | Repository record (10 December 2026) states OpenFreeMap publicly permits commercial use of its public instance without registration/API keys, requires OpenMapTiles/OpenStreetMap attribution, and provides no SLA (`docs/map-stack-compliance.md`, “Licensing and provenance”). Terms page <https://openfreemap.org/> was not re-fetched on 18 December 2026. No terms version/date recorded. |
| Caching / redistribution / customer-export implication | Tiles are requested by the browser at view time; no tile cache is stored by AtlasIQ. OpenStreetMap data is ODbL 1.0; producing derived databases or offline/bulk extractions from tiles is not established and would need separate review. |
| Commercial-use status | **Needs review** (display use recorded as permissive with attribution; no approver recorded; export/offline extraction unresolved) |
| Evidence | `docs/map-stack-dependencies.json` (`basemap`), `docs/map-stack-compliance.md`, `corridor_lifeline/dashboard_assets/mining-map.mjs` (style URL, attribution strings), `corridor_lifeline/mining_server.py` (CSP allowlist). |
| Approver | [APPROVER: founder — to complete] |
| Required action before paid pilot | Re-check and record current OpenFreeMap public-instance terms/date and attribution wording; confirm ODbL attribution is visible at all times when tiles load; keep exports free of tile/derived-database extraction; record approver/date, or budget a paid tile provider. |

### 9. VicEmergency — Victoria warnings (active fetch, conditional display)

| Field | Record |
|---|---|
| What is fetched / displayed | Fixed public endpoint `https://emergency.vic.gov.au/public/osom-geojson.json` is fetched by `HazardIntelligence` on each refresh alongside GDACS/EONET and cached in `hazard-intelligence.json`. When an HTTPS `ATLASIQ_PUBLIC_ORIGIN` is configured (required for non-loopback serving), `geospatial.py` excludes `source_id=vic` features from returned map data and marks the flood/fire layers as limited coverage. On the local loopback demo without public origin, VicEmergency polygons can still be displayed. |
| Current access mode | Anonymous public HTTPS GET. **Active fetch remains enabled in source regardless of display exclusion.** |
| Attribution shown | Per-feature `attribution: "State of Victoria, Australia"`, `terms_url: https://emergency.vic.gov.au/about-this-site/terms-of-use`, `licence_notice` stating local evaluation only and terms restrict reproduction/public communication, particularly commercial use. Persistent map attribution control still lists “Victoria warnings (local research)” even when features are excluded. |
| Terms version / date | Terms of use URL recorded in code (`VIC_TERMS`); not fetched or read in this session. Recorded repo position (`docs/hazard-source-verification.md`, `docs/free-feed-verification.md`): terms restrict reproduction/adaptation/public communication, particularly commercial use, without prior written permission. |
| Caching / redistribution / customer-export implication | Warning polygons are fetched and cached locally; excluded from public-origin API responses, but still requested from the provider. Written permission would be required for commercial display, caching or redistribution; none is recorded. |
| Commercial-use status | **Blocked** |
| Evidence | `corridor_lifeline/hazard_intelligence.py` (`VIC_URL`, `VIC_TERMS`, `FEEDS`, `parse_feed`, attribution/licence_notice), `corridor_lifeline/geospatial.py` (public-origin exclusion and `permission_notice`), `corridor_lifeline/mining_server.py` (hazard scheduler start), `docs/hazard-source-verification.md` (VicEmergency row), `docs/free-feed-verification.md`. |
| Approver | [APPROVER: founder — to complete] |
| Required action before paid pilot | Either obtain written VicEmergency permission covering commercial use/display and record it, or disable the VicEmergency fetch entirely for paid-pilot builds (including the cached copy) and remove it from attribution. Until then, treat as blocked; do not rely on public-origin filtering as a rights control. |

### 10. OpenAI model path — optional paid analysis

| Field | Record |
|---|---|
| What is fetched / displayed | `POST https://api.openai.com/v1/responses` from optional investigation, Chief/Auditor live-feed analysis and pilot analysis. Requests are bounded, read-only (no purchase/browsing/dispatch tools) and return provider IDs/usage receipts plus draft text. Live-feed analysis attaches a bounded cached source context (weather, provider notices, aircraft samples, GDELT metadata, curated hazards) and synthetic assessment inputs; no customer fuel readings are sent in the pilot path unless explicitly configured. Requests set `store: false` and send no file uploads. |
| Current access mode | Account API key and model name supplied through environment variables (`OPENAI_API_KEY`, `OPENAI_MODEL` / `ATLASIQ_OPENAI_MODEL`); no credential stored in the repository. No key is configured in the reviewed checkout. Model automation is an explicit opt-in with a daily attempt cap (local state), not an account-wide spend cap. |
| Attribution shown | Provider receipts store response/model IDs and token usage; user-visible text does not claim OpenAI endorsement. No required attribution recorded for the API path. |
| Terms version / date | Not recorded in the repository. Current OpenAI services terms/data-usage policy version/effective date, retention, training use, subprocessors and data residency were not reviewed. |
| Caching / redistribution / customer-export implication | Prompts include cached third-party source records; model responses and receipts are persisted in SQLite and can be exported. Customer data sent to the model would leave the local boundary to a third-party processor; retention/processing terms and customer notice would need review. |
| Commercial-use status | **Needs review** |
| Evidence | `corridor_lifeline/mining_ai.py` (`ENDPOINT`, `_request`, `store: False`, `_live_feed_context`), `corridor_lifeline/pilot.py` (`api.openai.com/v1/responses`, `store=False`), `corridor_lifeline/chief_ai.py`, `corridor_lifeline/mining_live_agents.py` (environment variables), `docs/platform-contracts.md`, `README.md` (paid model limits), `docs/agent-team/CONTINUATION-ACCEPTANCE.md` gate 3. |
| Approver | [APPROVER: founder — to complete] |
| Required action before paid pilot | Record current OpenAI terms/date, data-retention/training position, processing location and subprocessor disclosure; confirm `store:false` behaviour and that no customer operational inputs flow to the model by default (or obtain explicit customer consent); ensure a real monetary budget exists beyond the local attempt cap; record approver/date. |

### 11. Upstream code, fonts, data and artwork

| Item | Licence evidence in repo | Commercial-use status | Required action |
|---|---|---|---|
| Claude-Office adapted React components, room layout and original pixel artwork (revision `54766ef46dc755bdcaf88cfb7e049920f61ac270`) | MIT licence and NOTICE retained at `integrations/claude-office/LICENSE`, `NOTICE.md`, `MANIFEST.json`, `UPSTREAM.json`; restricted TV-show skin, audio and upstream server excluded per `NOTICE.md` | **Cleared** for the adapted defaults (notices retained; excluded assets not distributed) | Keep copyright/permission notice in every distributed copy and build; do not ship excluded skin/assets |
| Space Grotesk font | `corridor_lifeline/dashboard_assets/mining-font-LICENSE.txt` (SIL OFL 1.1) | **Cleared** (OFL 1.1 retained; bundled with project) | Keep licence text with any font redistribution; do not sell font by itself |
| MapLibre GL JS 6.21.0 | `corridor_lifeline/dashboard_assets/vendor/maplibre-LICENSE.txt`; `docs/map-stack-compliance.md` records BSD-3 and local hashes | **Cleared** (BSD-3, notice retained) | Retain notice in redistributions |
| deck.gl / luma.gl / loaders.gl / math.gl / probe.gl / Turf bbox / mjolnir / earcut / apache-arrow / flatbuffers / tslib / @mapbox/tiny-sdf | `docs/map-stack-dependencies.json` (MIT, BSD-2-Clause, Apache-2.0, ISC, 0BSD variants) and `corridor_lifeline/dashboard_assets/vendor/deck-LICENSES.txt` | **Cleared** (permissive licences; notice file retained) | Retain bundled notice file; re-check on dependency updates |
| Natural Earth 1:110m country geometry (`mining-world.geojson`, 177 features) | `docs/map-stack-compliance.md` records public-domain data with attribution retained in the local collection; fallback attribution shown | **Cleared** (public domain; reference only) | Keep attribution text; do not present as authoritative boundaries |
| Website photography (Unsplash-credited images and supplied originals) | Credits page present at `/assets/photo-credits` on the resolved Netlify target; `website/README.md` lists Unsplash filenames and supplied originals; no licence text stored | **Needs review** | Confirm each image's Unsplash licence/date and that supplied originals may be used commercially; record approver; keep credits visible |
| Fonts/typography and branding on marketing site | Space Grotesk OFL 1.1 (credits page notes Natural Earth outline) | **Cleared** for font; founder identity copy is own content | n/a |

### 12. Preserved-desk addendum (legacy corridor/weather workspace, if enabled for a pilot)

These are not in the main `/pilot` portal or map API, but the root README and `official_context.py`/`satellite.py`/`rail_notices.py` show they are active when the legacy desk or `--monitor`-style startup is used. Added here so the register covers "every enabled dependency actually used".

| Item | What is fetched | Attribution / terms recorded | Status | Required action |
|---|---|---|---|---|
| BOM WA/SA land warnings (XML feeds at `bom.gov.au/fwo/…`) | WA/SA warning XML | `official_context.py` `licence_note`: “BOM RSS is restricted to personal/non-commercial use”; `terms_url` points to the BOM RSS page | **Blocked** for commercial use as-is | Obtain BOM permission/licence or disable BOM warning display in paid-pilot builds |
| JMA Himawari Band 13 imagery (`jma.go.jp/bosai/himawari/data/satimg`) | 20-tile latest infrared mosaic | Source and `source_url` shown; terms not recorded | **Needs review** | Record JMA terms for commercial re-display or disable satellite imagery |
| ARTC public news feed (`artc.com.au/feed/`) | Operator news RSS, shown as stale-labelled context only | Source recorded; not live rail status; terms not recorded | **Needs review** | Record ARTC feed terms for commercial use or disable |
| OpenFreeMap/Open-Meteo in legacy weather workspace | Same as rows 4 and 8 | Same as rows 4 and 8 | **Blocked / Needs review** | Covered by rows 4 and 8 |

## Cross-cutting findings for the lead

1. **Default collection is not rights-gated.** In `corridor_lifeline/mining_server.py` the `--monitor` path starts `global_intelligence`, `hazard_intelligence`, `open_operations` and `news_intelligence` unconditionally. There is no per-provider enable flag tied to a rights decision. Before a paid pilot each provider must either have a recorded approval or be switched off in code/configuration; documentation alone does not stop the fetch.
2. **VicEmergency is fetched even when its features are hidden.** Public-origin exclusion happens at the geospatial response layer (`geospatial.py`), not at the fetch layer (`hazard_intelligence.py`). The register treats VicEmergency as blocked until the fetch itself is disabled or written permission is recorded.
3. **Attribution lives in two places.** Persistent MapLibre attribution credits GDACS, NASA EONET, ADSB.lol ODbL, Main Roads WA CC BY, Natural Earth and OpenFreeMap/OpenMapTiles/OSM (when loaded), plus “Victoria warnings (local research)”. USGS, Open-Meteo and GDELT credits appear only in per-record/source-inspector fields and source URLs. Whether that satisfies each provider's attribution requirement is unverified.
4. **Exports inherit third-party content.** Cached provider records with original URLs, timestamps and attribution can flow into cached API responses, investigation snapshots, briefings and report exports. No export carries a consolidated third-party credits/notices block; this should be added or exports limited to own data before paid pilots.
5. **No paid licences or written permissions recorded.** Open-Meteo commercial licence is not configured; ADSB.lol ODbL exports, GDACS/VicEmergency permission, GDELT terms, OpenAI data-processing terms and website photo licences are all unrecorded. Only the permissive vendored code/font/Natural Earth notices are evidenced in-repo.

## Verification and limits of this register

- Prepared from repository inspection only (source files, licence files, saved terms PDF, prior verification notes). No live provider endpoints were called, no terms webpages were re-fetched, no purchases or permission requests were made, no legal advice is given.
- GDACS terms text was read via local PDF stream extraction (no `pdftotext` installed); wording beyond the title and visible disclaimer clauses was not relied on.
- Approver placeholders are intentionally unfilled; no row should be described to a customer as “cleared” except the permissive vendored components whose licence notices are in the repository, and even those remain subject to founder review before external distribution.
- Website checks relevant to public claims/policies are recorded in `docs/agent-team/claims-continuation.md` (Wave 2 section) and are not repeated here.
