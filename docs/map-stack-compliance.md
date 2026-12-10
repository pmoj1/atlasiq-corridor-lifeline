# Map stack compliance — 10 December 2026

This is a concrete software/integration register, not a weighted score. It supplements the existing audit reports and preserves their historical findings. Mining remains a vertical within the global map; synthetic operations are not observed live assets.

Reference requirements: Master Technology Stack§2/§6; Master UI Redesign§6/§8/§14; Master Build§5. MapLibre is an explicitly permitted primary renderer; Mapbox does not need to be added alongside it. Optional Cesium/H3 are not acceptance requirements without demonstrated need.

## Software and actual use

| Specified component | Installed/included evidence | Actual responsibility / verification | Remaining boundary |
|---|---|---|---|
| MapLibre GL JS | Self-hosted6.21.0 module/worker/CSS/license; all five recorded file hashes match | Primary map, camera,2D/globe, controls and licensed OpenFreeMap style integration | Rendering/reference roads are not a routing engine or verified disruption feed |
| deck.gl | Self-hosted9.4.2 ESM with dependency notices; actual GeoJsonLayer and MapLibreOverlay imported/constructed independently | Actual source constructs interleaved MapLibreOverlay with four GeoJsonLayers, picking, visibility/opacity and native fallback; module/API smoke passed | A constructed object alone is not WebGL/render proof |
| Turf.js | @turf/bbox7.5.1 bundled with helpers/meta and notices | Real bbox function used by Fit assets; independent invocation returns expected bounds | Lightweight camera utility only; not authoritative risk/intersection analysis |
| GeoJSON | Locally served177-country Natural Earth reference collection; operational/source data use point/line features | Real serialized geography, fictional operations and source-linked events remain distinct | Not a live tile service or complete geospatial database |
| PostgreSQL/PostGIS | Current application persistence is SQLite; project imports/drivers/schema do not provide PostGIS | No ST_Intersects, spatial index, canonical geometry database or temporal exposure join | Authoritative hazard/corridor/customer matching remains missing |
| GeoAlchemy2/Shapely/pyproj | Not importable in project venv at baseline check | No validated server geometry/coordinate-transformation service | Do not claim geodesic distance or degrees-as-metres calculations |
| Vector basemap service | OpenFreeMap dark style at tiles.openfreemap.org, fixed CSP allowlist; Natural Earth fallback | Real style/vector data configured;10second style fetch and12second initialization fallback bounds | Public service has no guaranteed SLA; basemap roads/labels do not establish closures, route suitability or imagery coverage |
| CesiumJS/H3 | Not required or integrated in this scope | Optional conditional targets | Do not add competing engines merely for checklist compliance |
| Enterprise tenant spatial queries | No authenticated organization membership/RBAC | Current trusted demo scope only | Bbox filtering is display culling, not customer authorization or authoritative exposure |

## Licensing and provenance

Natural Earth states its raster/vector map data are public domain. The local country collection carries Natural Earth1:110m reference attribution and has177features. This supports reference geography, not official road status, current operational boundaries or tracking. [Official terms](https://www.naturalearthdata.com/about/terms-of-use/).

MapLibre is BSD3; redistribution must retain notices. The local license and per-file hashes were checked against the repository vendor manifest. [Official license](https://github.com/maplibre/maplibre-gl-js/blob/main/LICENSE.txt). Evidence: [baseline-vendor-provenance.json](../artifacts/map-build/review/baseline-vendor-provenance.json).

Current deck integration documentation recommends MapLibreOverlay for supported MapLibre releases. A pinned integration must be tested against its actual release API; do not assume a Mapbox-named adapter or globe support is interchangeable across versions. [Official integration guide](https://deck.gl/docs/developer-guide/base-maps/using-with-maplibre).

OpenFreeMap's official site currently permits commercial use of its public instance without registration/API keys, requires OpenMapTiles/OpenStreetMap attribution and provides no SLA. These terms support an actual configured OpenFreeMap basemap; they do not establish routing suitability, hazard verification or unrestricted bulk/offline extraction. [Official service and attribution](https://openfreemap.org/). No paid-provider entitlement or tracking coverage is implied. Any additional tile/imagery provider needs its own endpoint, attribution, license/usage policy and credential handling verified.

## Acceptance boundaries

Viewport/bbox filtering selects displayed records; it does not establish route/hazard intersections or closures. A real forecast at an illustrative mine coordinate is not telemetry, a flood footprint or verified road impact. Observed source event time, forecast valid time, fetch time and unknown model initialization must remain separate. Missing/stale values must remain visibly unknown/stale.

Only supplied operational features/source reports may render. Synthetic assets/routes require explicit labels. Unconfigured vessels, aircraft, fleet positions, hazards and road-status layers must remain unavailable; no animated invented tracking or generated hazard polygons. Geographic proximity or frontend spatial tests cannot upgrade operational verification.

The final integrated review checks actual deck usage/picking, globe alignment or explicit compatibility fallback, camera-response generation/abort handling, layer controls, source/freshness inspection, selection coherence, same-origin CSP/worker paths, and map/WebGL failure fallback. Browser/render verification belongs to the lead's observed evidence; this document will not call source inspection a screenshot test. Full enterprise isolation/PostGIS and licensed broad feeds remain separate gates.

## Independent final integration checks

- Backend geospatial suite: **4 tests passed**. Additional independent endpoint/geometry/provenance probes: **10/10 passed**, including offset-aware requested time versus actual hourly frame, null measurements/stale original timestamps, future-source unknown status, antimeridian vertices and unavailable tracking/hazards. Evidence: backend-independent-results.json and geospatial-focused-results.json under artifacts/map-build/review/.
- Actual map-controls script executed in an explicit DOM/fetch VM harness: **4 checks passed** for stale asynchronous JSON suppression,15second request deadline, preference/bounds validation and stationary-camera refresh after source changes. This is not a browser rendering test. Evidence: map-controls-source-refresh.cjs and source-refresh-final.log.
- Vendored deck bundle:990,832bytes, SHA256 b9f0a2f8fda0a78df6689ed51ede87067d4136b7535e23de6936ab7aab5cb57a matches manifest. Thirty dependency notice entries are present, including luma9.4.3, math/loaders and Turf dependencies. GeoJsonLayer/MapLibreOverlay object construction and real Turf bbox invocation passed using bundled Node. Evidence: final-deck-provenance.json and deck-module-smoke.json.
- Source review confirms dynamic self-hosted SDK import, four backend-derived GPU layers, source-aware pick tooltips/selection, fixed OpenFreeMap style URL, omitted external credentials/referrer, same-origin SDK/worker CSP, geometry validation, timeout fallback to local reference geography, native-overlay fallback on deck failure and retained SVG when WebGL fails. Native event paint now accepts status/health consistently.
- Review findings corrected during integration: dateline culling excluded valid route vertices; requested forecast selection time was incorrectly labeled as frame validity; raw map fetch lacked a deadline/generation guard; cached viewport features did not react to source changes. These were rechecked in source and the bounded probes above.

The lead additionally observed the actual running main8780 browser: deck after-render flag true, deckStatus ready,4assets/2routes/4cached forecast points/0external-event points. A native pointer click at613,677 picked forecast-1 through the deck layer callback (weather), and the visible inspector showed its cached source, original fetch, actual valid_at, stale status and unknown model initialization. The lead also verified globe/SVG/native fallback and route search/relationship inspection, with no new console errors reported. These are attributed lead observations, not a second reviewer-controlled browser run; [observation summary](../artifacts/map-build/review/lead-browser-observation-summary.json).

The saved integrated backend run inspected by this reviewer passed237tests in8.007seconds; see [lead log](../artifacts/map-build/lead/backend-tests.log). Independent14 SDK/geometry assertions also passed on the final bundle; this remains distinct from the lead's actual GPU/pointer evidence.

No remaining demonstrated blocker was found for the narrow connected map-display scope after the recorded fixes. PostGIS remains absent (also confirmed by the founder); viewport/Turf utilities do not replace it. Enterprise authorization, broad licensed feeds, authoritative temporal geometry exposure, detailed tracking/imagery and hosted operation remain incomplete or separately gated. Previous audit files remain unchanged. No fresh model/paid-provider request, deployment or DNS change occurred.
