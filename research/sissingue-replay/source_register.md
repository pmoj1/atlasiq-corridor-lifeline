# Source register — retrieved 14 December 2026

| Source | Pages | Coverage / availability | Retrieval and gaps |
|---|---|---|---|
| [September quarter](https://perseusmining.com/wp-content/uploads/2023/10/FY2023-24-September-Quarterly-Activities-Report.pdf) | 6–8; tables on 3 and 7 | July–September 2023; issued 24 October 2023, time unknown | Text accessed through web retrieval. Direct PDF request returned HTTP 403; original PDF not downloaded. Exact disruption dates absent. |
| [Annual report](https://perseusmining.com/wp-content/uploads/2024/08/Annual-Report-2024.pdf) | PDF page 3, note 1 | FY2024; archive lists 28 August 2024 | Text accessed through web retrieval. Defines notional cash flow as (average sales price − AISC) × production ounces. Direct download 403. Operating-review corroboration incomplete. |
| [December 2018 quarter](https://perseusmining.com/wp-content/uploads/2019/06/20190122_December-2018-Quarterly-Report_Final-1.pdf) | 6–7 | September wet season into December quarter; issued 22 January 2019 | Web text accessed after initial open failed. Direct download 403. Comparator only. |
| [2018 mine plan](https://perseusmining.com/wp-content/uploads/2021/09/Sissingue-Life-of-Mine-Plan-2018.pdf) | Figure 1 | 2018 plan | Search extraction identifies a 47 km connection. Full open failed. No verified 2023 route geometry or plant/pit coordinates extracted. |
| [CHIRPS2](https://chc.ucsb.edu/data/chirps/) | Product description | 0.05° gridded estimates | Product verified; no CHIRPS samples retrieved. Initial incorrect path returned404; corrected global_daily/tifs/p05 and africa_daily/tifs/p25 paths returned429. No repeated fetch after rate limiting. General product unavailability not established. |
| [Official archive](https://perseusmining.com/reports/) | Reports index | Multiple years | Links checked; archive upload dates for migrated 2018 files differ from original report issue dates. Use report issue date. |

English and French searches did not verify a dated local road closure. No public-road incident is asserted. Station coverage and gridded sampling remain incomplete, rather than established unavailable. No archived forecast retrieved. Source availability dates are not exact timestamps.

## Actual regional data acquired

| Source | Coverage / retrieval | Provenance and limitation |
|---|---|---|
| NASA POWER daily API, full request in ../sissingue-acquisition/retrieval_receipt.json | 1 June–30 September2023; retrieved2026-12-14T11:36:57.800324+00:00 | Actual JSON bytes retained. MERRA2 PRECTOTCORR,122 UTC daily estimates,0 missing. Historical availability unknown. Researcher-selected regional sample10.3666667,-6.2166667, not surveyed mine asset. |
| [NASA daily API](https://power.larc.nasa.gov/docs/services/api/temporal/daily/) | Current docs accessed14December2026 | Confirms explicit UTC parameter; default is local solar time. Request and response use UTC. |
| [NASA meteorological methodology](https://power.larc.nasa.gov/docs/methodology/data/sources_meteorology/) | Current docs accessed14December2026 | Native MERRA2 resolution0.5°latitude×0.625°longitude; retrospective values can be revised. Current service timing does not verify exact2023 availability. |
| [Perseus/CECAF ESIA](https://perseusmining.com/wp-content/uploads/2019/07/2015-Updated-Approved-Sissingu%C3%A9-Gold-Project-ESIA-FINAL-French-.pdf) | PDFp92, printed3.02 Table3.1; coverMarch2016; original release date unknown | Kanakono station context. Latitude typography and datum ambiguous; no surveyed station or plant/pit coordinates asserted. Web text accessed; PDF bytes not downloaded. |

Raw NASA SHA256: `3ee9be10fb732dde91cd5292ac122db1d0ca1adb5fc548d2f59130c9ae712c69`. Regional August74.54mm and Q3 255.20mm differ from company site totals327mm and>766mm. Differences remain unresolved, not corrected or normalized. Regional rainfall is reconstruction context only, not eligible historically available replay input.
