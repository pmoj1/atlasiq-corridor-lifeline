# Free map-feed implementation verification — 11 December 2026

This increment was implemented in the GitHub checkout on `codex/free-provider-connections-20261210`, from `f1aca18`. It is a local controlled demo, not a production or hosted acceptance claim.

## Connected behavior

Three new bounded, durable collectors feed the existing authenticated geospatial API: hazard intelligence (GDACS and NASA EONET, plus provisional local Victoria warnings), open operations (Main Roads WA and ADSB.lol), and GDELT Events export metadata. GET viewport/source reads use cache only. Independent collector errors, gaps, timestamps and quota state remain exposed. The combined refresh starts four collector groups including the existing USGS/Australian forecast group. The 15-minute scheduler requires the local service/Mac to remain running.

The map uses existing MapLibre/deck.gl/Turf infrastructure, actual supplied Polygon/MultiPolygon/Point geometry, road lines, reported aircraft positions and machine-coded news points. Layer toggles/opacity/search/source details and global/Australian navigation remain available. Rail toggles control existing OpenFreeMap railway cartography; no rail operating feed is implied. World views are explicitly capped at 1,000 displayed records; zooming changes the returned subset.

No point buffers, invented fire perimeters, fabricated aircraft trajectories, article headlines or model receipts were created. Offset-free GDACS dates display the raw time with “timezone not supplied”. GDELT date-only event date, ingestion, batch and retrieval remain distinct; one real record referred to 11 December 2025 despite ingestion on 11 December 2026.

## Observed live results and failures

Actual initial main-process collection returned two Malaysia flood polygons, 28 NASA fire-category points, 70 cyclone-context geometries, four WA road notices and 49 Perth-area aircraft, plus 500 GDELT metadata records. NASA's saved response held 41 events; 30 latest supported event geometries were retained, including two explicit cyclone-name records. The first verified GDELT export held 1,056 rows, 32 missing supported geocodes and 524 geocoded rows excluded by the 500-feature cap. This is explicitly partial coverage.

Later refreshes encountered a real GDACS per-event flood geometry failure. The primary flood source reports an error; no fresh polygon coverage is inferred. Browser testing exposed that this failure initially discarded prior geometry. The correction retains existing actual polygons as stale with original retrieval times; a successful authoritative empty response clears them. Since that earlier running process had already overwritten its polygon cache, subsequent snapshots honestly contain zero flood geometries until a successful provider refresh. Older screenshots prove earlier rendering only, not current flood availability.

Final recorded deck after-render receipt: fires28, cyclones70, roads4, assets4, routes2, earthquakes446, forecasts21, aircraft47, news378, floods0. These are viewport/cap-dependent counts, not complete global totals. The source cache separately held 468 earthquakes and 500 news records. No new browser console errors were observed. Aircraft positions age stale after 120 seconds, and the minimum attempt interval suppresses excessive requests without resetting source times.

Browser checks covered the combined refresh, enabled/disabled layer controls, actual GPU flood hide (count became zero), source disclosures, world navigation, Perth CBD detail, original source links and date separation. The final UI uses the combined status to keep its hazard sub-receipt synchronized. Evidence is under `artifacts/hazards/lead/`; independent source/schema/failure checks are under `artifacts/hazards/review/` and described in [source verification](hazard-source-verification.md).

## Verification and operational limits

Full backend suite, Node frontend checks, Python/JavaScript syntax, OpenAPI drift and offline corridor demo were executed. Final verification: 299 backend tests and 13 frontend checks passed; syntax and OpenAPI drift passed. Exact output is in the lead test logs. Independent reviewers checked source geometry, quota persistence, historical news dates, bounded ZIP parsing and flood retention. This does not establish exhaustive accessibility, performance, commercial licensing or production security.

API authentication/Host/Origin/CSRF boundaries remain intact. Fixed source allowlists, response/decompression bounds, strict request bodies and durable aircraft quotas are enforced. Corrupt aircraft quota state blocks outbound requests. Main Roads attribution, ADSB ODbL and other source notices remain visible. Victoria commercial/public-use permission is unresolved; its geometry is excluded when a public origin is configured. No source articles are downloaded. Feed content is data, not execution instructions.

Live vessels, customer telematics and rail operating status remain unconnected. FIRMS requires registration; EONET points are a distinct capability. Current collectors do not automatically establish weather-to-route causality, mine loss or approve actions, and this increment did not make paid model calls. SQLite remains the runtime store; PostgreSQL/PostGIS, durable cloud workers, enterprise identity and verified hosted deployment remain outstanding. No purchase, push, DNS or cloud deployment was performed in this work session. The existing local workflow CLI worker was restarted separately; it is not a cloud worker.
