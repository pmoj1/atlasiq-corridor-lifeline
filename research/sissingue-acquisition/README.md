# Regional rainfall acquisition — 14 December 2026

## Files and method

- `nasa_power_regional_utc_raw.json`: actual NASA POWER API response, 2,434 bytes. Retained unchanged.
- `daily_rainfall_regional.csv`: 122 daily regional estimates, 1 June–30 September 2023. Blank `available_at` means the exact historical publication time is unknown. `replay_eligible=false` excludes this revised retrospective series from claims about when a real alert could have occurred.
- `retrieval_receipt.json`: source URL, SHA256, API version, recorded retrieval time and totals.
- `retrieve_power.py`: stdlib-only reproducible retrieval and conversion. Run `python research/sissingue-acquisition/retrieve_power.py` from the repository root. It replaces this directory's raw response, CSV and receipt with a fresh retrieval. Values may be revised by NASA, so compare checksums.

Product: NASA POWER MERRA2 `PRECTOTCORR`, corrected precipitation. The response identifies MERRA2, API v2.10.5 and mm/day. The query explicitly requests UTC and the response header confirms UTC; each row is a daily precipitation value. A full day at a mean rate in mm/day yields the same numerical daily amount in mm. NASA documents a 0.5° latitude × 0.625° longitude native grid. This is coarse regional reanalysis, not a mine rain gauge, satellite-only observation or forecast.

Sampling request: latitude 10.3666667, longitude −6.2166667, WGS84 API query coordinates. The API echoes rounded geometry 10.367, −6.217; these do not constitute surveyed coordinates. The research reference was chosen in the Kanakono area after consulting the company's ESIA Table 3.1. That table lists Kanakono as a rain-gauge station 8.82 km from Sissingué, but its latitude typography (`10, 22 N`) and datum are not sufficiently clear to assert an exact surveyed station point. The sampled coordinate must therefore remain labelled **researcher-selected regional reference**. It is neither the Sissingué processing plant nor either Fimbiasso pit. No verified plant/pit location was recovered.

## Comparison without correction

| Period | NASA regional estimate (mm) | Company reported site rainfall (mm) |
|---|---:|---:|
| June 2023 | 192.10 | unknown |
| July 2023 | 144.38 | unknown |
| August 2023 | 74.54 | 327 |
| September 2023 | 36.28 | unknown |
| July–September 2023 | 255.20 | greater than 766 |

These substantially disagree. Different sampled geography, coarse grid averaging, modelling and measurement methods can contribute; their relative contribution is not established. Do not scale the series to company totals or treat this comparison as site validation. A threshold that triggers or does not trigger on this series does not establish how AtlasIQ would have performed at the mine.

## Primary sources

1. NASA product methodology and grid: https://power.larc.nasa.gov/docs/methodology/data/sources_meteorology/ (accessed 14 December 2026). Explains revisions and native resolution.
2. NASA daily API: full URL retained in receipt and retrieval script. Actual response supplies parameter units, time standard, values and source.
3. CECAF/Perseus environmental study, document cover March 2016 despite filename saying 2015: https://perseusmining.com/wp-content/uploads/2019/07/2015-Updated-Approved-Sissingu%C3%A9-Gold-Project-ESIA-FINAL-French-.pdf — PDF page 92, printed page 3.02, Table 3.1. Web text retrieved. Full PDF bytes not downloaded. Historical publication timestamp unverified.

## Other acquisition results and boundaries

- CHIRPS corrected paths attempted once each: `https://data.chc.ucsb.edu/products/CHIRPS-2.0/global_daily/tifs/p05/2023/chirps-v2.0.2023.08.01.tif.gz` and `https://data.chc.ucsb.edu/products/CHIRPS-2.0/africa_daily/tifs/p25/2023/chirps-v2.0.2023.08.01.tif.gz` both returned HTTP 429. No CHIRPS bytes retrieved. No repeated request after rate-limit responses.
- Company 2020 site layout (https://perseusmining.com/wp-content/uploads/2020/09/02276535.pdf, search extraction Figure/site layout) identifies plant and pit arrangements but no verified point coordinates were extracted. Full web open failed.
- Secondary map services provide settlement/quarry centroids. They were not substituted for plant/pit positions.
- Older technical reports contain drill collar coordinates; collars were not silently substituted for pit centres.
- No verified public station observation series, pit/plant points, actual 2023 route geometry, archived forecasts, exact disruption time or first-awareness time recovered in this bounded acquisition.
