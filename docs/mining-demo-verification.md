# Mining demo verification — 10 December 2026

## Implemented and observed

- Additive mining engine and standalone dark browser interface. Original dashboard, maps, weather collectors and macOS code were preserved.
- Synthetic mining site, diesel dependency, inventory, consumption, reserve, delivery time/quantity and downtime cost.
- Deterministic calculations through a fixed horizon; contingency comparison includes option cost and net cost avoidance. Numbers are assumptions, not calibrated predictions.
- Explicit source investigation with original URLs and observation/retrieval timestamps. Direct USGS refresh fetches M2.5+ earthquake context for seven days; up to 20 recent global reports are displayed. No flood, route closure, mine impact or supplier commitment is verified by this feed.
- Optional Responses API integration with two read-only tools over the stored assessment and evidence. At most three model rounds, sanitized errors and `store: false`. Both required tools must be inspected for a completed narrative. No dispatch or purchasing tool exists.
- SQLite assessment, investigation and decision persistence; approvals bind to the exact stored assessment and option. Reviewer identity is self-reported. No external action executes.
- Cloud-only service isolation, shared-token login, session cookies, same-origin/CSRF checks, bounded requests, basic refresh/AI rate limits, security response headers, nonroot deployment preparation and persistent volume.

## Automated checks

Using `/Users/a111/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3`:

1. `-m unittest discover -s tests -v`: final full run passed **100 tests**. An earlier run passed 99 before the additional monetary-overflow regression was added. Existing map/weather, workspace, corridor, closure-review and workbook checks passed alongside mining tests. Full checks ran in this environment with socket binding working.
2. `-m unittest discover -s tests -p 'test_mining*.py' -v`: **18 tests passed**, including finite/invalid input handling, reserve floor, delivery quantity, fixed comparison horizon, arithmetic overflow, stale/future/missing evidence, cookie authorization, cross-origin/CSRF denial, immutable assessment/decision persistence, AI tools/failure and explicit source outages. Independent reviewer also ran these 18 tests successfully.
3. `-m corridor_lifeline demo --out /tmp/atlasiq-mining-regression-demo`: exited 0, with 2022 LOW 0/100 and 2024 CRITICAL 100/100, both complete for configured fixture inputs. Fixture weather remains illustrative.
4. `node --check corridor_lifeline/dashboard_assets/mining.js`: passed. HTML checks found 33 unique IDs and four valid fragment links. `zsh -n 'Start Mining Demo.command'`: passed.

## Browser and live-source observations

The in-app browser loaded `http://127.0.0.1:8780`, showed the expected 38.4-hour runway, 9.6-hour interruption and A$240,000 exposure, completed deterministic evidence review, opened the alternative-supplier review, and recorded a synthetic planning approval with an explicit “No external action executed” result. Desktop layout was visually inspected. The test decision used temporary storage, separate from the final durable local service. The final small UI copy/input-lock corrections were source-checked and syntax-checked; a subsequent browser reload was interrupted before dispatch. Mobile layout and JSON download interaction were not browser-tested.

A direct real USGS check returned status `ok`, 21 displayed provenance records (feed plus 20 events), source generation `2026-12-09T16:18:48Z` and retrieval `2026-12-09T16:19:35.720015Z` (10 December in Perth). These distinct timestamps were retained. No real mine incident was inferred. This proves that one fetch succeeded, not continuous service availability or comprehensive coverage.

Independent review found and confirmed repairs for monetary overflow, editing inputs during pending requests, incorrect feed description, approval reason length mismatch, missing container catalogue, Compose origin/model omissions and health-route mismatch. No remaining blocker was found for the controlled local synthetic demo.

## Unverified or unavailable

- Docker is not installed here: container image build, Compose startup, volume permissions and deployed health remain unexecuted. Artifacts are prepared, not certified runnable in a cloud environment.
- No live OpenAI account/model call was made; key and model need server-side configuration. Mocks verified request and tool behavior only.
- No HTTPS reverse proxy, cloud account, paid hosting or domain control was configured. Founder selected a subdomain of `atlasiqco.com`; ownership remains unverified.
- No customer accounts, multi-tenant isolation, SSO, calibrated prediction model, live mine inventory/supplier integration, background mining monitoring or outbound alerts are implemented in this isolated demo.
- Source rights and customer data handling require review before commercial use. No new assertion about commercial permissions was made from public accessibility.

## Run and rehearse

Double-click `Start Mining Demo.command`, or follow the root README command. Open http://127.0.0.1:8780. Keep the server running and Mac awake. The current session leaves the local service running with durable `output/mining/mining.sqlite3`; this is not an installed background service and does not survive a Mac restart automatically.

Rehearsal for Tuesday 15 December: reset synthetic demo → explain assumptions → run evidence investigation → optionally refresh USGS context while explaining its limits → compare alternative supply → record a planning decision → export JSON. The deterministic path works offline; real-source refresh and AI require their respective connections. See [deployment preparation](../deploy/mining-demo/README.md) and [repository/domain audit](mining-audit.md).
