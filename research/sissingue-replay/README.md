# AtlasIQ — Sissingué replay evidence

Implemented in the existing AtlasIQ repository. See `agents/GITHUB_PUBLICATION.md` for publication and hosted deployment status. The macOS cloud client loads the hosted application; no native rebuild is required for this page. No new native macOS build was performed.

## Launch the integrated case

From this updated repository checkout, run:

```sh
python3 -m corridor_lifeline.mining_server --port 8780
```

Open `http://127.0.0.1:8780/`, then **More → Sissingué replay**, or open `http://127.0.0.1:8780/sissingue-replay` directly. A configured workspace token still applies. Use the same Python environment as the existing project (README recommends Python 3.12; `.venv/bin/python` after `make setup`). No monitoring flag is needed. The case's page, styles, scripts and replay data are bundled locally; source-document links require internet only when opened. Existing Australia's default workspace is preserved.

## Evidence and correction

The company report describes July–September 2023 impacts, not an incident on a verified September date. Reported quarter rainfall exceeded 766 mm; August recorded 327 mm. Production was 10,570 oz, reported down 25%. Notional cash flow shifted from +US$2m to −US$1m. The US$3m change is financial context, not measured weather damage or avoidable savings. See the September quarter report pp. 6–8 and source_register.md.

The 2018 comparator documents pit-access restrictions and feed-sequencing changes; keep it outside the 2023 replay.

## Financial decision view

The page now opens with a financial scenario: suitable higher-grade feed is prepositioned to replace lower-grade feed while total ore processing stays fixed. Editable assumptions produce potential quarterly contribution after incremental costs, including losses in the downside example. Defaults yield approximately US$149,479 in contribution, not measured historical savings. Full formulas, source inputs and assumptions: `../../docs/sissingue-value-case.md`. Rainfall playback is supporting evidence, not the value calculation.

## Two supporting rainfall modes

- **Illustrative walkthrough:** seven simulated rainfall steps, with no historical dates. An assumed review rule uses a three-step total of at least 60 mm. Its first trigger is simulated step 5 (12 + 22 + 31 = 65 mm). This is an engineering example, not a calibrated site rule or a historical warning.
- **Regional historical reconstruction:** actual downloaded NASA POWER/MERRA2 PRECTOTCORR daily estimates, 1 June–30 September 2023, sampled at a researcher-chosen regional reference (10.3666667, −6.2166667). It is not a surveyed station, processing-plant or pit point. The coarse meteorological grid is 0.5° latitude × 0.625° longitude. It cannot establish mine-level daily rainfall. Original availability timestamps were not verified, so none of these records is eligible to establish a 2023 alert. Under the same assumed 60 mm/three-day rule, this series produces **no crossing**. The threshold has not been lowered to force one.

Daily totals are in mm/day over UTC days; Africa/Abidjan is UTC+0. No archived issued forecast was obtained.

| Rainfall comparison | Company site report | Regional retrospective estimate |
|---|---:|---:|
| August 2023 | 327 mm | 74.54 mm |
| July–September 2023 | >766 mm | 255.20 mm |

The disagreement is unresolved. The regional estimate uses a coarse gridded product and a different spatial reference from the company's site measurement. Those differences are possible explanations, not a verified attribution. Do not normalize the series to force agreement or call it a reproduction of the mine's weather.

## First alert and unknowns

No actual first alert time is supported. **Lead time against site response unknown.** The precise interruption date, first site awareness, available alternatives, suitable stockpiles, actual costs, and 2023 haul-road geometry remain unknown. No savings calculation is made.

Verified plant/pit coordinates were not obtained. `sites_and_route.geojson` therefore retains three named assets with null geometries and no invented road. The schematic dependency is conceptual, not a geographic haul route. Do not substitute settlement positions or public driving directions.

## Files and field definitions

CSV files use UTF-8, comma separators and ISO dates. Empty fields and JSON null mean unknown, never zero.

- `daily_rainfall.csv`: 122 regional retrospective daily estimates. `available_at` stays blank and `replay_eligible` false. Grid, sample point, product, UTC and retrieval fields accompany each row.
- `mine_daily_rainfall_missing.csv`: 122 blank mine rainfall records; explicitly missing, never inputs.
- `company_rainfall.csv`: reported aggregate site totals; `greater_than` preserves the quarter's inequality. Never disaggregate them into daily records.
- `incident_timeline.csv`: reporting windows and source issue dates. Blank `incident_date`/`source_available_time` are deliberate. Period boundaries are not incident timestamps.
- `sites_and_route.geojson`: named assets, unknown coordinate precision/datum and null geometry.
- `outcomes.json`: company results, separate from alert inputs, with weather-only loss and proven savings null.
- `illustrative_inputs.csv`: visibly simulated step inputs.
- `source_register.md`: source URLs, pages, coverage, acquisition dates and gaps.
- `verify.py`: offline data-contract verification.
- `../sissingue-acquisition/`: original NASA JSON bytes, checksum receipt, regional CSV, retrieval script and source-method notes.

Original Perseus PDFs were not downloaded: direct requests returned HTTP 403. Company values were transcribed from accessible official document text via web retrieval, retaining source/page references. A wrong CHIRPS path returned 404; corrected paths returned 429. This does not establish general product unavailability. Public station coverage remains unverified.

## Reproduction

Run `python3 research/sissingue-acquisition/retrieve_power.py` from the project root to repeat NASA retrieval; inspect its output and compare the receipt/checksum, because a later product revision can change values. Raw original bytes remain in `nasa_power_regional_utc_raw.json`. Run `python3 research/sissingue-replay/verify.py` to check local evidence contracts. See the source register for original report links. Current retrospective downloads do not prove those values were available in 2023.

## 60-second walkthrough

“Perseus reported that wet conditions disrupted ore haulage and reduced the grade being processed. This case tests a concrete response: move suitable feed to the plant before access is lost. With the base assumptions, protecting about 153 ounces has approximately US$302,000 of metal value. After the additional costs, the model shows about US$149,000 of quarterly contribution. Change the quantity, grade or costs and the result updates; the downside case loses money. The comparison uses company operating figures, while feed availability and response costs are assumptions. This shows the decision economics. It does not prove what the mine could have done or establish permanent savings.”
