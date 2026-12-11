# Hazard and remaining live-layer source verification

Independent review, 10 December 2026. This document records public-source research and bounded requests, not commercial clearance or comprehensive coverage. Raw responses and sanitized request summaries are in `artifacts/hazards/review/`.

| Source/layer | Accountless access and observed result | Meaning and remaining limits |
|---|---|---|
| GDACS FL static | HTTP200,12 Point features | Event/affected/global centroids are not flood polygons. No point buffers permitted. |
| GDACS FL individual geometry | HTTP200,453580bytes,3features (MultiPolygon/Point/Polygon) | Provider-reported affected/global geometry is not automatically observed inundation. Current adapter static-only does not imply this endpoint is integrated. |
| GDACS WF static | HTTP200,valid empty FeatureCollection | Successful empty observation, not provider failure or proof of no fires. Must age stale. |
| GDACS TC static | HTTP200,108features | Actual model wind-band polygons, uncertainty cones and position areas; also points/tracks. Latest episode flag does not establish an active cyclone. Offset-free dates retained raw/unknown. |
| VicEmergency | Parent retrieved actual warning polygons; independent source/schema review | Published warning area, not inundation/burned footprint. Exclude planned burns. Threat Reduced is not an active-fire assertion. Public endpoint does not grant commercial redistribution rights. |
| ADSB.lol | Independent HTTP200,86aircraft near Perth within250nautical miles | Receiver-reported aircraft positions, not full-world coverage or guaranteed flight identification. No key/account500requests/day/IP; ODbL1.0 obligations. |
| Main Roads WA | Independent anonymous HTTP200,1polyline report | Use ClosureTyp to distinguish closed/open with caution/open with conditions. WA only; not rail or worldwide road coverage. Catalogue CC BY4.0. |
| GDELT GEO2 | Public documented keyless URL; bounded current request returned HTTP error | News-mentioned locations/geocoding, not verified operational incidents. No successful current connection established by this review. |
| OpenSky | Official docs describe anonymous400credits/day | Alternative aircraft API; no new request tested here. Terms/commercial agreement require review. ADSB.lol is currently proven alternative. |
| AISStream | Requires existing API key; closed to new signups; shutdown31December2026UTC announced | Not usable as a new accountless vessel connector. No other anonymous live AIS source verified. |
| NASA FIRMS | Free MAP_KEY requires email registration | Not available anonymously under current no-account instruction. Hotspots are detections, not fire perimeters. |
| Australian static roads/rail | Basemap/network geometry may be available | Network presence does not verify closure, train position or service operation. No live rail-status source verified. |

## Exact sources and requests

GDACS fixed feeds: [FL](https://www.gdacs.org/xml/gdacsFL.geojson), [WF](https://www.gdacs.org/xml/gdacsWF.geojson), [TC](https://www.gdacs.org/xml/gdacsTC.geojson). Actual FL geometry request: `https://www.gdacs.org/gdacsapi/api/polygons/getgeometry?eventtype=FL&eventid=1104167&episodeid=18`. API swagger timed out in one bounded probe; this does not negate successful static feeds. [Official quickstart](https://www.gdacs.org/Documents/2025/GDACS_API_quickstart_v2.pdf) requires GDACS acknowledgement and points to [detailed terms](https://www.gdacs.org/documents/2025/GDACS_Terms_of_use_Mar_25.pdf). Terms PDF downloaded; full legal interpretation has not been independently completed.

[VicEmergency feed](https://emergency.vic.gov.au/public/osom-geojson.json) is linked by official CASA RPAS guidance. However, [production VicEmergency terms](https://emergency.vic.gov.au/about-this-site/terms-of-use) restrict reproduction/adaptation/public communication, particularly commercial use, without prior written permission. A technically public request and government link are not a blanket redistribution licence. Retain this as provisional local evaluation and obtain applicable rights before publication/commercial deployment.

[ADSB.lol current official API limits](https://www.adsb.lol/docs/open-data/api), [keyless documentation](https://www.adsb.lol/docs/open-data/free-adsb-api): actual request `https://api.adsb.lol/v2/lat/-31.95/lon/115.86/dist/250`. The whole-world raw re-api is feeder-only; do not describe bounded public API coverage as that product.

[Main Roads official catalogue and CC BY4.0](https://catalogue.data.wa.gov.au/dataset/mrwa-webeoc-road-closures), [layer schema](https://services2.arcgis.com/cHGEnmsJ165IBJRM/arcgis/rest/services/WebEoc_RoadClosures/FeatureServer/4). Exact bounded GeoJSON request recorded in `remaining-source-probes.json`; requests use outSR4326, resultRecordCount100 and explicit fields. Service pagination/transfer-limit must remain visible if exceeded. UpdateDate is provider information; retrieval time must not become a fresh verified closure timestamp.

[GDELT official GEO2 docs](https://blog.gdeltproject.org/gdelt-geo-2-0-api-debuts/) explicitly acknowledge geocoding errors. [OpenSky API](https://openskynetwork.github.io/opensky-api/rest.html), [AISStream announcement/docs](https://aisstream.io/documentation.html), [official AISStream repository](https://github.com/aisstream/aisstream), [FIRMS key requirement](https://firms.modaps.eosdis.nasa.gov/api/map_key/).

## Australian flood alternatives are not interchangeable

BOM National Flood Gauge Network catchments are static drainage areas, not active inundation. [DEA Water Observations](https://knowledge.dea.ga.gov.au/data/product/dea-water-observations-landsat/) are satellite-time surface-water observations with capture/extent limitations; they are not immediate nationwide flood boundaries. [Queensland FloodCheck](https://www.qld.gov.au/emergency/dealing-disasters/disaster-types/flood/for-councils-and-flood-practitioners/flood-data-and-resources/floodcheck-queensland-application) is historical/study discovery, not real-time warnings. Do not substitute any of these for live observed flood extent.

## Independent implementation review

Initial `hazard_intelligence.py` inspection confirmed bounded2MBcompressed/decoded source reads, fixed allowlisted feeds/redirect hosts, finite/ranged polygon coordinates, closed rings, depth/vertex/feature limits, no synthetic buffers, separate retrieval health and raw provider validity, retained failures and atomic cache replacement. Structural validation is not topology validation or authoritative spatial intersection.

A focused independent probe found a stale-empty defect: a two-day-old empty successful WF response returned source/overall `ok` and fire layer `empty`. Evidence: `independent-empty-stale-probe.json`. Sent to backend owner for repair; this initial result is preserved. Final regression/review results will be recorded separately; no fresh full-suite or browser verification is claimed here.

## Independent recheck — 11 December 2026

Executed `.venv/bin/python -m unittest tests.test_hazard_intelligence tests.test_open_operations tests.test_geospatial tests.test_geospatial_global_api -v`: **33 tests passed**. Captured fresh output and command in `focused-tests-20261211.log` and `.json`. These tests use injected responses and previously recorded provider payloads; this review made no new provider request. Recorded10December payloads are historical evidence, not fresh11December positions or hazards.

The original stale-empty defect is closed: independent original-shape probe now returns source/overall/fire-layer `stale`. Polygon holes and dateline coordinates remain preserved; malformed rings and nonfinite coordinates are rejected, points are not buffered, and GDACS raw date uncertainty remains explicit. Current adapter additionally makes at most one actual FL geometry request per refresh, with incomplete coverage disclosed. Public-origin feature filtering checks the actual normalized `source_id=vic`.

New independent failure probe: malformed existing operations cache reports an initial error, then refresh invokes the injected aircraft callback with a reset empty quota ledger and clears the error. This loses prior durable attempt history and can undermine the400-attempt rolling budget. Reported **P1**: fail closed for aircraft requests when an existing quota ledger cannot be loaded/validated; distinguish legitimate first run from lost history. Evidence `final-independent-probes.json`; no real aircraft request made by this probe.

Additional **P2** source inspection: public-origin VIC feature exclusion recomputes returned counts, but extension layer `available`/`status` can remain inherited from the excluded local snapshot. A VIC-only layer should not advertise public availability with zero retained total geometry. Sent to lead for integration repair. Product remediation is outside this reviewer’s file ownership; these findings remain open until independently rechecked.

### Narrow fix verification — 11 December 2026

Both recorded findings are closed for the reproduced cases. Independent corrupt-ledger refresh followed by process-object restart produced **zero aircraft callbacks**, persisted `recovery_required=true`, preserved unknown usage as `attempts_last_24h=null`, and kept a visible recovery error. Independent public-origin VIC-only fixture returned zero VIC features with `available=false`, `status=limited_coverage`, zero counts and a permission notice.

Fresh focused suite: **36 tests passed** (21 operations,9hazards,6geospatial/API). Command remains the four-module unittest command above. Raw log: `fix-recheck-tests-20261211.log`; independent observations: `fix-recheck-20261211.json`. No external requests were made. This verdict does not yet include the subsequently proposed NASA EONET integration, and is not a commercial licensing or production-security clearance.

### NASA EONET integration review — 11 December 2026

NASA EONET is a separate accountless curated-event source, not a replacement for FIRMS detections or authoritative warnings. The fixed request is `https://eonet.gsfc.nasa.gov/api/v3/events?status=open&days=30&limit=100`. [Official v3 documentation](https://eonet.gsfc.nasa.gov/docs/v3) states that event geometry is Point/Polygon paired with a date, often defaulting to00:00Z, and that closure metadata may not represent the absolute event end. Original-provider source references must remain visible; EONET inclusion is not independent verification of an active hazard.

Source review confirms latest supplied geometry is retained without invented perimeter; categories, provider references, closed metadata and geometry date remain present; `observed_at` remains null. Wildfire-category entries explicitly warn that prescribed fires may be included; severe storms become cyclone context only with an explicit cyclone/hurricane/typhoon title. Unsafe reference URLs and future/malformed geometry dates are rejected. Point cache geometry is allowed only for the EONET source; independent probes reject the same Point under all four original sources. An independently constructed legacy four-source cache still loads without error.

Final focused command adds `tests.test_hazard_eonet` and `tests.test_free_feed_integration` to the previous four modules: **45 tests passed**, raw output `final-eonet-tests.log`. Additional independent observations are in `eonet-independent-probes.json`. No new provider request was made. Lead-reported live41-event retrieval is separate evidence, not independently repeated here; no browser/render verification is claimed by this reviewer. No new critical defect identified within this reviewed scope.

### GDELT Events export and recorded NASA replay — 11 December 2026

The earlier GDELT GEO2 endpoint failure remains historical evidence. A different supported path is now implemented: fixed HTTPS `https://data.gdeltproject.org/gdeltv2/lastupdate.txt` plus its single Events2.0 export ZIP. This does not fabricate a successful GEO2 connection. No article is downloaded; article URLs are references, and labels are event-code/location labels rather than purported headlines.

Independent `tests.test_news_intelligence` run: **8 tests passed**, log `news-independent-tests.log`. Source checks confirm fixed source host/path and bounded redirect destinations,10-second request deadlines,2MBcompressed/8MBdecoded limits, single exact ZIP entry,61tab-separated columns,500features/3000rows limits, finite/ranged coordinates, sanitized errors, read-only cached GETs, restart retention and stale-empty handling. Manifest size/MD5 checks establish transfer integrity only, not authenticity. [Official Events2.0 codebook](https://data.gdeltproject.org/documentation/GDELT-Event_Codebook-V2.0.pdf) describes daily event dates, separate DATEADDED ingestion and estimated location centroids. These are machine-coded reports, not confirmed incidents or precise operational exposure.

Independently replayed the lead-recorded `/tmp/atlasiq-gdelt-export.zip` offline using recorded batch20261211084500,65059bytes and MD5`830e04c86b42339661be5c8aaf72d75b`:1056rows,0invalid,32missing geocodes,500features retained and524additional geocoded rows excluded by cap; status`partial`. Retained event dates span2025-12-11,2026-11-11 and10–11December2026 despite11December ingestion. Every retained `observed_at` stays null. Current ingestion cannot establish current incident occurrence.

Also independently replayed recorded `/tmp/atlasiq-eonet-probe.json`:41events produce30Points,11unsupported exclusions and0invalid. This independently checks the saved response parsing, not a new NASA availability/currentness request. Results: `recorded-news-nasa-replays.json`. No new provider or article request was made; only official documentation was browsed. No new critical blocker found in this source/parse/cache scope. Main rendering and subsequent combined API integration remain the lead’s separate checks.

### Final flood acquisition failure check — 11 December 2026

Independent source review and rerun of `tests.test_hazard_intelligence tests.test_hazard_eonet` completed: **16 tests passed**; raw log `flood-retention-final-tests.log`. A failed bounded per-event FL geometry acquisition is now an explicit source error, causing the cache merge to retain prior polygons with their original retrieval timestamps and stale state. Failure gaps and acquisition metadata remain visible; initial failure produces no invented geometry. A structurally valid successful empty geometry collection replaces and clears prior geometry. A response containing only invalid geometry is treated as acquisition failure rather than authoritative emptiness. No new blocker found in this narrowly reviewed correction; no provider requests were made.
