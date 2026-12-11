# Global/Australia map and control verification

10 December 2026. This report addresses the reported layer/source clicks and geographic coverage. Earlier audit reports remain unchanged. Review product access was read-only; additional evidence is under artifacts/map-global/review/. No paid model, provider subscription, installation, deployment or DNS change was performed by this reviewer.

## Click/state root cause and repair

The previous renderLayers() rebuilt the complete layer-manager subtree on every viewport/source refresh and legacy checkbox change. That destroyed open Source details, focused sliders and pointer targets between pointerdown and click. Raising z-index alone could not preserve those nodes. Absolute disclosure content was also subject to its map-panel overflow/layout, so actual browser hit-testing remained necessary.

The corrected implementation retains keyed row/checkbox/range/details/source-link nodes and updates metadata separately. It preserves details.open and a focused slider's value. Layer content is portaled to document.body in a fixed scrollable drawer, above the map rather than clipped by a resized panel. Native disclosure/close/Escape handling remains explicit.

Independent actual-script VM checks passed4/4: row/details/link identity plus open/focus/value survive refreshed metadata; a configured source with0viewport records stays controllable; World/Australia request explicit extents without inventing features; minute refresh reads cached viewport records only while Command is visible. This harness simulates DOM/fetch; it does **not** establish actual browser pointer hit-stack behavior. See controls-state.cjs and controls-state.log. Initial harness adaptation errors for newly required AtlasIQ.api/setInterval were corrected; they were not product failures.

## What global and Australian coverage mean

| Layer/source | Actual supplied data | Explicit limitation |
|---|---|---|
| Global basemap | OpenFreeMap/OpenStreetMap vector cartography, detailed labels where tiles exist | Reference cartography, not verified road status, heavy-vehicle routing or live operations |
| Offline reference | Natural Earth coarse country geometry | Not local Australian detail or a complete boundary/road dataset |
| USGS global context | Worldwide M2.5+ earthquake catalogue from the past7days, bounded validated cached records | Not every earthquake, all hazards, all news or all operational disruptions |
| Australian forecast cache |17 fixed reference localities across WA,NT,QLD,SA,NSW,ACT,VIC,TAS;48hourly frames per locality when supplied | Point model forecasts, not an Australia-wide observation grid, warning polygons, mine telemetry or a point in every quick-view city |
| Existing mining weather | Four separate illustrative West African forecast points | Fictional operation coordinates; national data do not overwrite this contract |
| Assets/routes | Existing explicitly fictional mine/supplier/route network | Not Australian customer facilities, ship/aircraft/vehicle positions or verified corridor exposure |
| Unconfigured hazard/tracking sources | Disabled/unavailable registry entries | No fabricated flood/fire polygons, vessel/aircraft/fleet locations or simulated live coverage |

World and Australia/region quick views move the camera. They do not connect a provider, create operational records or establish comprehensive regional coverage. A source can be configured and available while the current viewport contains zero records; that is distinct from an unconfigured source or failed retrieval. The UI must retain this distinction rather than disable a source merely because a region is empty.

ASGS is the Australian Bureau of Statistics' statistical-area classification, with its own boundary products and editions. No ASGS boundary ingestion is implemented in this map; OSM labels/roads are not ASGS boundaries. [Official ABS description](https://www.abs.gov.au/statistics/statistical-geography/australian-statistical-geography-standard-asgs). OpenFreeMap permits public-instance commercial usage with required OpenMapTiles/OpenStreetMap attribution and no guaranteed SLA. [Official source and attribution](https://openfreemap.org/). Those terms do not confer operational verification or access to other tracking/hazard feeds.

## Persistence, timing and source integrity

The new public context service validates fixed-source responses, uses bounded reads/timeouts/redirect policy, persists its own public cache atomically, deduplicates provider IDs and preserves observation/update/generation/retrieval times separately. GET status/features read cached data and never collect a provider or call a model. Optional explicit scheduling is a backend activity, enabled separately; restart does not silently enable it. It still requires an awake/running host.

Australian forecast model initialization remains unknown when not supplied. Forecast valid time and retrieval time do not become observations or model-run verification. Null measurements remain null. Read-time aging and failed refreshes mark retained data stale and preserve original source timestamps. Empty catalogues are not an operational all-clear. Different selective requests during a busy refresh are explicitly rejected rather than silently accepted/dropped; identical requests coalesce.

Independent cache/coverage probes passed8/8, covering constructor/GET no-fetch behavior,17point Australian serialization, missing measurement/model-run values, empty viewport availability, unconfigured sources, actual cache restart, read-time aging and failed-refresh retention. Focused global/parser/geospatial tests14/14 passed, plus the new API integration2/2 passed. These tests use clearly injected USGS/model-format fixtures with actual temporary files/threads/SQLite and sockets forbidden. They are not fresh external-provider verification. Evidence: sources-independent-results.json, source-focused-results.json and api-integration.log.

## Additional defects found during this review

**Canonical source precedence — fixed and rechecked.** An older legacy context record originally overrode the same provider ID from the new durable catalogue. The independent fixture showed old coordinates and pointstatus=current while the catalogue layer was stale after failure. The corrected merge prefers canonical revisions and applies retrieval freshness to legacy fallback. The same fixture now retains new coordinates and stale status. Original and repaired evidence are separate: legacy-canonical-precedence-initial.json and legacy-canonical-precedence-after-fix.json.

**Global per-layer display budget — fixed and rechecked.** The initial limit500 ordering placed all earthquakes before weather. With600valid catalogue fixtures and17cached Australian points, all500slots were consumed before any weather point; the Weather layer was enabled but invisible globally. The corrected bounded ordering preserves small asset/route/weather layers before the larger catalogue, and the normal client requests up to1000records. The identical stricter limit500 fixture now keeps all17forecast points and still reports truncation. Original/repaired evidence: world-layer-budget-initial.json and world-layer-budget-after-fix.json. This is a display-priority fix, not a claim that capped results are complete.

## Browser and integrated acceptance

The lead observed actual browser drawer and Source details remaining open through refresh; checkbox toggles, source links/metadata and Escape closure passed. The lead also reported511global cached USGS records plus21forecast points on the GPU map (17Australian+4illustrative West African), and visible Perth street/building cartography. World copies were disabled after browser inspection revealed repeated-world rendering. These are attributed lead observations, not a second reviewer-controlled pointer/hit-stack test. Initial public retrieval reported511events/17sites/816forecast hours, source times retained; this reviewer did not make a fresh external fetch.

Independent final rechecks passed the canonical-source precedence regression, global limit500 weather-preservation regression,8cache/coverage checks,4actual-control-script VM checks and2new API integration tests. Focused14global/parser/geospatial tests previously passed in this same increment. No aggregate full-suite count is inferred; the lead's saved integrated logs are the authority for that count.

No remaining demonstrated blocker was found for this narrow control/global-map display correction after those fixes. PostGIS authoritative exposure, enterprise organization isolation, broad licensed global feeds, ASGS ingestion and hosted/Mac-off independence remain separate incomplete capabilities. Closing the browser does not stop an explicitly enabled backend scheduler; switching off its host still does.

## Final integrated acceptance

The lead's final full suite passed **250 tests in8.117seconds**, with11 existing frontend tests, Python/JavaScript syntax and actual OpenAPI drift checks also passing. [Integrated evidence](../artifacts/map-global/lead/integrated-verification.json), [backend log](../artifacts/map-global/lead/backend-tests.log) and [live public-source receipts](../artifacts/map-global/lead/live-source-receipts.json) retain exact scope. Actual main-browser World view showed a single global map with511 earthquake reports and21 forecast points. Australia view showed17 Australian forecasts plus10 catalogue reports within its viewport. Perth CBD showed readable street names, roads and building outlines with the adapted Atlas basemap palette. No captured new main-browser console error.

The main source drawer retained its open disclosure after cached refresh; checkboxes, source metadata/link targets and Escape closure worked. The actual authenticated Refresh public feeds button completed and returned511events/17Australianpoints/816hours with original source timestamps and scheduler_alive=true. The backend scheduler runs every900seconds while the host is awake; no model calls occur in this public-source collector. Global coverage counters and the visible intelligence queue now use actual geospatial source records without changing historical model evidence. Region preferences persist; missing-region catalogue records do not imply an all-clear.

Screenshots: [global](../artifacts/map-global/lead/global-map.jpg), [Australia](../artifacts/map-global/lead/australia-map.jpg), [Perth street detail](../artifacts/map-global/lead/perth-detail.jpg). Basemap palette modifications retain provider attribution and underlying geometry. No new licensed tracking feeds, authoritative hazard exposure, customer operational data or cloud deployment is inferred.
