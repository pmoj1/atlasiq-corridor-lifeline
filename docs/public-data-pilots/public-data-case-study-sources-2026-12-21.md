# Public data AtlasIQ can legally use — sources and an honest case study

Prepared 21 December 2026. Research only: no outreach, signups or spending.
Not legal advice; check each licence at build time and keep attribution records.

## Short answer

Yes, AtlasIQ can build a real, named, public-data case study today — of a
**corridor event**, not of a customer. The strongest material is WA
government open data (Main Roads closures, DFES warnings, FuelWatch prices)
under Creative Commons licences, plus Bureau of Meteorology and Geoscience
Australia material where the specific product is CC BY. A company name can
appear on the page only as the subject of its own public reporting (annual
report / ASX announcement), never as an AtlasIQ customer, user or endorser
without that company's written permission.

## Sources

### 1. Main Roads WA — road closures, incidents, roadworks (best source)
- **Data:** live road closures/incidents/roadworks used in the Main Roads
  Travel Map, incl. closure type, incident type (flooding, bushfire, detour),
  geometry. Datasets: WebEOC Road Closures / Incidents / Roadworks / Events.
- **Access:** data.wa.gov.au catalogue; ArcGIS GeoServices REST API, GeoJSON,
  CSV, KML. No key for the open datasets.
- **Licence:** Creative Commons Attribution 4.0 (CC BY 4.0). Required credit
  style: "The Commissioner of Main Roads is the creator and owner of the
  data… accessed pursuant to a Creative Commons (Attribution) Licence."
- **Frequency:** live/most-recent feed behind Travel Map; catalogue harvest
  updates discoverable within 24 hours. Poll politely (minutes, cache).
- **AtlasIQ use:** core disruption signal — corridor closure detection,
  closure history if AtlasIQ archives snapshots itself (the feed is current
  state, so start archiving now to build a historical record).
- Sources: https://catalogue.data.wa.gov.au/dataset/mrwa-webeoc-road-incidents
  · https://data.wa.gov.au/discover-hundreds-new-road-and-traffic-datasets

### 2. DFES / Emergency WA — warnings and incidents
- **Data:** community warnings (flood, fire, storm), incident points/areas,
  total fire bans, warning areas with "what to do" text.
- **Access:** designated feeds — CAP-AU/RSS warnings (public), SLIP ArcGIS
  services for incident/warning geometry (free SLIP account + request access
  to DFES Restricted EmergencyWA User Group; outcome within ~5 business days).
  Legacy api.emergency.wa.gov.au is **not** a designated feed — do not build
  on it.
- **Licence:** warnings CC BY-ND 4.0 — commercial use permitted, attribution
  required, **warning content must not be altered** (republish verbatim,
  link to emergency.wa.gov.au). Some geometry datasets CC BY 4.0; check per
  dataset.
- **Frequency:** ~5 minutes.
- **AtlasIQ use:** hazard context around a corridor (flood/fire warning
  polygons intersecting route), displayed verbatim alongside AtlasIQ's own
  runway analysis. Never edit warning text; AtlasIQ analysis sits beside it.
- Sources: https://catalogue.data.wa.gov.au/dataset/dfes-emergencywa-warning-points-dfes-070
  · https://dataquoll.io/guides/states/wa · https://fuel-compass.com/credits/

### 3. Bureau of Meteorology — weather, flood, water
- **Data:** forecasts, severe weather/flood warnings, observations, rainfall,
  river levels (Water Data Online), climate archives.
- **Access:** website + free FTP forecast/warning/observation products;
  registered-user real-time feeds; Water Data Online SOS2/KiWIS services
  (no credentials); paid data licence for specialised/commercial products.
- **Licence — read carefully:** mixed. Material explicitly marked CC BY 4.0
  is reusable commercially with attribution ("Bureau of Meteorology,
  © Commonwealth of Australia. Licensed… under CC BY 4.0"). Content with no
  stated terms: personal/internal use only, **no commercial supply without
  permission**. Radar/high-res/specialised data may need a paid data licence
  agreement. Free FTP products are stated "not for commercial use."
- **Frequency:** warnings/observations minutes–hourly; water data ~daily
  (providers send at most daily, ~24h processing).
- **AtlasIQ use:** cite BOM rainfall/warning facts in a reconstruction with
  attribution; for live commercial product use, either use CC BY-marked
  products only or get a BOM data licence. Do not scrape bom.gov.au pages
  into a paid product on assumed rights.
- Sources: https://www.bom.gov.au/copyright · https://reg.bom.gov.au/reguser/

### 4. FuelWatch WA — fuel prices
- **Data:** retail prices by station/product (today; tomorrow's from 2:30pm,
  locked 24h), terminal gate (wholesale) prices, historic price files.
- **Access:** official RSS feed
  (https://www.fuelwatch.wa.gov.au/tools/rss) with product/suburb/region/day
  parameters, up to a week back, one day per request; historic CSV downloads.
  Undocumented site JSON exists — do not rely on it commercially.
- **Licence:** RSS reuse on FuelWatch's own terms — acknowledge FuelWatch
  with a link to www.fuelwatch.wa.gov.au wherever prices appear. Historic
  prices on data.wa.gov.au are CC BY 4.0. There is no blanket CC licence on
  the live feed, so keep the credit and do not resell raw feed access.
- **Frequency:** daily cycle (tomorrow's prices 2:30pm, effective 6am).
- **AtlasIQ use:** price context for options ("top-up at X c/L vs burn-cut"),
  regional diesel price trend on case-study page, with FuelWatch credit.
- Sources: https://www.fuelwatch.wa.gov.au/tools/rss
  · https://www.fuelwatch.wa.gov.au/industry/terminal-gate-prices
  · https://fuel-compass.com/credits/

### 5. Geoscience Australia / Digital Earth Australia
- **Data:** topographic/hydrology layers, flood and fire mapping inputs,
  satellite-derived water observations (DEA), hotspots, place names,
  Australian Rainfall & Runoff design inputs.
- **Access:** data.gov.au, GA eCat, DEA STAC/OGC services, downloads.
- **Licence:** mostly CC BY 4.0 per dataset (check each; some legacy DEA
  collections licence "unknown" — skip those). Attribution:
  © Commonwealth of Australia (Geoscience Australia).
- **Frequency:** dataset-dependent (hotspots near-real-time; base layers
  periodic).
- **AtlasIQ use:** corridor flood-prone segments, catchment/terrain context,
  map base layers, "this segment floods" evidence in reconstructions.
- Sources: https://publicdata.au/cth/geoscience-australia/
  · https://data.arr-software.org/about

### 6. ABS + National Freight Data Hub — freight context
- **Data:** freight/transport statistics, trade, regional indicators
  (aggregate only).
- **Access:** ABS Data API (SDMX REST, keyless since Nov 2024), downloads.
- **Licence:** CC BY 4.0 (excl. logos/trademarks/microdata/third-party).
- **Frequency:** monthly/quarterly/annual by series.
- **AtlasIQ use:** market sizing and "why this corridor matters" context on
  the case-study page and in decks. Not an operational signal.
- Sources: https://data.co/datasets/abs-australia (API/licence summary;
  verify at abs.gov.au before publishing figures)

### 7. Port and rail public notices
- **Data:** ARTC network closure/reopening notices, freight operator customer
  notices (e.g. Sadleirs, Kenter during Mar 2024 Nullarbor flood), port
  authority notices (Fremantle Ports, Pilbara Ports — check each site's
  terms; generally factual notices, quote briefly with attribution/link).
- **Access:** public web pages/PDFs; no general open API or CC licence —
  treat as copyrighted text: use the **facts** (dates, locations, status)
  in AtlasIQ's own words, short attributed quotes only, link to source.
  Do not scrape at scale or republish notice archives wholesale.
- **Frequency:** event-driven.
- **AtlasIQ use:** rail corridor status timeline in reconstructions;
  "road closed AND rail closed" compound-disruption evidence.
- Sources: https://www.sadleirs.com.au/customer-notice-rail-network-delay-nullarbor-flood/
  · https://kenter.com.au/network-closure-east-west-flooding-rawlinna-wa/

### 8. Company annual reports / ASX announcements
- **Data:** listed companies' own statements on closures, supply disruption,
  fuel costs, force majeure (e.g. Coles' reported Perth DC in-full/on-time
  rate slumping to ~50% in March 2024 during the rail closure, reported in
  media from company statements).
- **Access:** ASX announcements platform, company investor pages (public).
- **Licence:** copyrighted documents. Facts can be reported in AtlasIQ's own
  words with citation; short quotes for reporting/commentary; **no logos,
  no implication of customer/endorsement/partnership**.
- **AtlasIQ use:** named-company impact evidence: "In March 2024, [Company]
  publicly reported X during the closure" — with link. This is journalism-
  style citation, not a customer logo wall.
- Source example: https://www.vibewire.com.au/?p=345595 (verify against the
  original ASX/annual-report document before publishing any figure)

## Proposed honest case study: Eyre Highway + Trans-Australian rail, March 2024

**Verified event spine (public sources):**
- Early–mid March 2024: extreme rain over Goldfields/Nullarbor (155mm+ in
  24h at Rawlinna; 200mm+ parts of south-east WA in 24h to 9am Tue 12 Mar;
  BOM severe weather/flood warnings current).
- Eyre Highway closed between Norseman and Eucla (709km stretch, main
  east–WA road freight route); reopened Tue 12 Mar morning, closed again
  5pm, reopened Wed 13 Mar with extreme-caution/water-over-road advice.
- Trans-Australian rail closed from Sun 10 Mar (flooding Rawlinna–Naretha,
  >1m water over track); reopening estimates slipped repeatedly
  (14 → 23 → 27 Mar → Easter); rail traffic resumed Sat 30 Mar 2024;
  freight backlog/backlog-clearing notices ran into April.
- NHVR/Main Roads WA/SA emergency notices 19 Mar 2024 allowed larger road
  trains Port Augusta–WA border to substitute for rail.
- Sources: https://aapnews.aap.com.au/news/wa-cut-off-as-atypical-weather-floods-roads-rail
  · https://bigrigs.com.au/2024/03/13/eyre-highway-reopens-following-flooding/
  · https://www.sadleirs.com.au/customer-notice-rail-network-delay-nullarbor-flood/
  · https://wp2.nhvr.gov.au/node/3982/printable/pdf
  · https://annualreports.mainroads.wa.gov.au/AR-2024/performance/performance-measures.html

**Reconstruction layer (clearly labelled illustrative):**
- One illustrative remote site profile: usable fuel, reserve, burn
  (power/fleet/camp), normal resupply route via the corridor.
- Run AtlasIQ logic against the real closure timeline: runway countdown
  from closure, decision deadlines (latest safe tanker dispatch before
  closure; burn-cut trigger; top-up window on 12 Mar brief reopening),
  ranked options priced in hours, what changes when rail is also out
  until 30 Mar.
- Every site number labelled "illustrative site — example burn/reserve,
  not a real customer." Closure/rainfall/rail dates labelled with sources.

**Truthful website wording:**
> **Public-data reconstruction — Eyre Highway, March 2024**
> AtlasIQ rebuilt the March 2024 Nullarbor flood closures from public
> sources (Main Roads WA, Bureau of Meteorology, ARTC/operator notices)
> and ran its fuel-runway model for an illustrative remote site.
> The closure timeline is real and sourced. The site, its tank and its
> burn rate are examples — this is not a customer case study, and no
> company named here uses or endorses AtlasIQ. Companies are mentioned
> only where they publicly reported impacts, with links to their reports.

**Naming a company as a customer requires:** that company's written
permission (email from an authorised person is enough to start; a short
signed logo/case-study consent is better), agreed wording/figures, and
their approval of the final page. Until then: no logo wall, no "trusted
by", no named "case study" implying use — public-report citation only.

## Build order
1. Start archiving Main Roads WebEOC snapshots now (history is the asset).
2. Publish the March 2024 reconstruction page with source links + labels.
3. Add FuelWatch price context + DFES/BOM warning context with credits.
4. In buyer calls, offer the same reconstruction on the prospect's own
   corridor/site numbers — that becomes the first real case study, with
   permission, after a paid pilot.
