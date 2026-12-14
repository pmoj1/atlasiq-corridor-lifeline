# Sissingué: historical replay and savings evidence audit

14 December 2026. Existing AtlasIQ behavior; no product code changed.

## What you can honestly showcase

Perseus documented a real ore-haulage problem in July–September 2023. AtlasIQ's existing financial calculator can demonstrate the economics of preparing suitable higher-grade feed before access deteriorates. **It does not establish that the feed was available, that AtlasIQ could warn in time, or that Perseus could have saved a particular amount.**

Verdicts:

- Historical advance warning: **insufficient evidence**. Missing usable as-of inputs produced UNKNOWN, not an early warning.
- Regional rainfall reconstruction: **demonstrated calculation, poor site agreement**. No crossing of the existing illustrative threshold; not a mine-gauge replay.
- Existing editable financial model: **demonstrated arithmetic under assumptions**. Base US$149,479; downside −US$51,917; upside US$397,813, all modeled quarterly contribution, not verified savings.
- Actual weather-only loss and avoidable savings: **unknown**, retained as null.

## Existing work preserved

A fresh GitHub fetch revealed a newer Sissingué feature, published independently after the previous local checkpoint. The audited remote main was `a9d58b726da265051c900815530bc607ec20b9eb`; its financial source commit was `faa38be3e286c5d0ab2f2fb73cdf9fc69e935c33`. It already included a financial view, regional acquisition, evidence gaps and tests. This audit does not replace it or make its regional reconstruction into a forecast.

The [existing method](../../docs/sissingue-value-case.md) explains the financial assumptions. The [existing replay pack](../sissingue-replay/README.md) contains its data contracts. One sentence there says no savings calculation is made; read that as no **demonstrated historical savings**: the newer financial view does calculate an illustrative contribution. This audit supplies the explicit distinction.

The older Desktop checkout was not used as the authoritative application. README.md, AGENTS.md, agents/STATUS.md and the publication handoff were read. Existing corridor, road-watch and continuity source files were byte-identical between the local checkpoint and audited remote main. They were executed without patches. The existing financial JavaScript was extracted from the pinned remote commit, hashed and executed with Node. It is retained as a research input snapshot, not a new product feature.

## The real event

Company: Perseus Mining. Operation: Sissingué complex, northern Côte d'Ivoire. Dependency: ore from Fimbiasso East/West satellite pits to the central Sissingué mill. This is an ore-feed/haulage disruption, **not an established fuel shortage, export-port closure or public-road closure**.

The [24 October 2023 quarterly report](https://perseusmining.com/wp-content/uploads/2023/10/FY2023-24-September-Quarterly-Activities-Report.pdf), pages 6–8, attributes mining/haulage impacts to very wet conditions. It reports >766 mm in the quarter, including 327 mm in August, and reduced availability of higher-grade ore. Extract: “This unusually heavy rainfall seriously impacted mining and associated ore haulage operations.” Exact interruption days, road geometry, first awareness and mitigation timeline are absent.

[December-quarter follow-up, issued 24 January 2024](https://perseusmining.com/wp-content/uploads/2024/02/02764967.pdf), page 7, reports improved access/feed conditions, 17,981 oz production and US$1,498/oz AISC. It supports recovery after wet conditions eased; it does not establish how much September production was permanently lost versus deferred.

## Available-before versus learned-after

Decision cutoff: **1 July 2023 00:00 UTC**, also local Côte d'Ivoire civil time, before the reported July–September window. No exact incident onset is invented.

A [government press review dated 23 March 2023](https://www.gouv.ci/doc/1679655658GOUV%20Revue%20de%20Presse%20-%2023%20mars%202023.pdf), page 5, reproduces a seasonal rainfall outlook for March–July. Exact publication clock unknown. That is broad seasonal context; it cannot specify August rain, a haul-road closure date or an hourly site threshold. It was not converted into synthetic hourly observations or a fresh warning RSS.

The [26 July 2023 prior-quarter report](https://perseusmining.com/wp-content/uploads/2023/07/20230726-ASX-Release_Quarterly-Report-June-2023_Final.pdf) supplies earlier operating values but was published **after** this cutoff. It is excluded from advance inputs even though the quarter it describes ended in June. October and January reports are outcomes only. No archived SODEXAM site forecast, originally issued warning feed or dated mine rainfall series was recovered.

## Actual execution

Commands from the repository root:

```sh
.venv/bin/python /tmp/sissingue-existing-audit/research/sissingue-replay/verify.py
.venv/bin/python research/sissingue-historical-audit-20261214/replay.py --out /tmp/atlasiq-sissingue-audit-20261214
.venv/bin/python -m unittest discover -s /tmp/sissingue-existing-audit/tests -p test_sissingue_value.py -v
.venv/bin/python research/sissingue-historical-audit-20261214/replay.py --out /tmp/atlasiq-sissingue-audit-20261214-reproduced
```

The temporary existing-source folder was extracted with `git archive origin/main` at the pinned commit. Reproduce this audit directly with the committed replay.py; it includes the exact financial snapshot and regional CSV it executes, so that temporary folder is not required for the main replay.

Results are in [actual-output/summary.json](actual-output/summary.json), the raw assessment/draft/history subfolder and financial output files. The research wrapper calls the existing `run_once` function because the CLI has no arbitrary historical clock option. It does not change application behavior.

| Check | Actual result | Interpretation |
|---|---|---|
| As-of corridor pipeline | UNKNOWN 0/100, incomplete | No recovered usable observation or warning; incompatible transport-status evidence missing |
| Warning adapter | RSS publication time missing | Missing archive remains missing; no empty all-clear feed |
| Weather adapter | Empty observation series | No later observed rain substituted |
| Transport adapter | Null timestamp rejected | A rail contract is not a verified Ivorian haul-road contract |
| Continuity | `fuel_l must be a finite number` | No fictional stock or consumption supplied |
| Road-watch configuration probe | Sampling point outside Australian bounds | This existing road-watch configuration cannot accept Côte d'Ivoire; global basemap navigation does not remove that limit |
| Empty hourly forecast assessment | Unknown; no windows; no draft | No historical permit/enquiry trigger established |
| Existing financial tests | Four passed | Arithmetic, negative cases, caps, missing values and break-even behavior checked |

The geography probe uses the existing researcher-chosen regional reference only as an out-of-Australia diagnostic, not a surveyed mine point. The missing-data assessment's static ECMWF label does not mean a 2023 forecast exists. The generic generated rail draft is a software output retained for audit, not a suitable Sissingué operational instruction. No email was sent.

Seven output files reproduced byte for byte. Stdout matched after normalizing the output-directory path. The initial literal stdout comparison failed because the two temporary directories had different names; no analytical difference was hidden. No full regression suite, browser QA or live-model test is claimed for this research session.

## Regional rainfall does not validate warning

The already-published NASA POWER/MERRA2 series contains 122 UTC-day estimates, 1 June–30 September 2023. All 122 CSV values matched the retained NASA raw JSON, SHA256 `3ee9be10fb732dde91cd5292ac122db1d0ca1adb5fc548d2f59130c9ae712c69`. This is a December 2026 retrieval; every historical `available_at` remains blank and replay eligibility false.

Regional August total: 74.54 mm versus company site 327 mm. Regional quarter: 255.20 mm versus company >766 mm. Maximum three-day regional total: 45.07 mm. The existing illustrative 60 mm/three-day rule has **zero crossings**, and was not lowered to manufacture a success.

[NASA methodology](https://power.larc.nasa.gov/docs/methodology/data/sources_meteorology/) describes coarse gridded, retrospective/revisable meteorology; [daily API documentation](https://power.larc.nasa.gov/docs/services/api/temporal/daily/) distinguishes UTC from its default local solar time. Grid/sample differences may contribute to disagreement, but the cause is unresolved. The series does not establish site weather, an issued forecast, first alert or warning lead time.

## Financial evidence and the limits of “could have saved”

Public outcome comparisons are transcribed separately in [reported-outcomes-NOT-advance-input.json](inputs/reported-outcomes-NOT-advance-input.json). Values are historical, USD and rounded as published.

| Metric | June quarter | September quarter |
|---|---:|---:|
| Gold produced | 14,035 oz | 10,570 oz |
| Gold sold | 11,888 oz | 6,548 oz |
| Ore milled | 394,727 t | 348,373 t |
| Processed grade | 1.19 g/t | 1.04 g/t |
| Recovery | 93.0% | 90.5% |
| Realised price | US$1,985/oz | US$1,974/oz |
| AISC | US$1,805/oz | US$2,095/oz |
| Rounded notional operating cashflow | +US$2m | −US$1m |

Production fell 3,465 oz (24.69%, reported as 25%). Multiplying that difference by September's realised price gives **US$6,839,910 of gross comparison value**, not measured lost revenue, lost profit or potential savings. It assumes the prior quarter is a valid counterfactual and extra gold could be sold at that price; neither is established. Gold sales and gold production differ. The reported cashflow measure is not accounting profit or actual bank-cash movement.

The US$3m rounded cashflow swing cannot be assigned to weather alone or AtlasIQ. Table8's footnote includes US$3m of excess waste stripping in September AISC. The arithmetic AISC uplift (US$290/oz × 10,570 oz = US$3,065,300) is of similar scale, but that does not establish causation or recoverability. Subtracting the rounded stripping item mechanically gives about US$1,811/oz; **this is a diagnostic arithmetic bridge, not a restatement of Perseus's results or a like-for-like weather-adjusted cost**. June comparability, stripping schedules, denominators and accounting classification need site/accounting records. None of this amount is claimed as avoidable by software.

### Existing scenario, transparently reproduced

The existing calculator assumes suitable feed replaces the **same** milled tonnes, uses 90.5% recovery and US$1,974/oz, deducts assumed incremental costs, and caps ounces at the observed quarter difference. That cap is a scenario boundary, not proof of avoidable ounces. Its 1.19 g/t protected-feed proxy is June blended grade, not verified available Fimbiasso stockpile grade.

| Preset | Assumed prepared feed | Assumed grade | Assumed extra cost/t | Modeled quarterly contribution |
|---|---:|---:|---:|---:|
| Downside | 10,000 t | 1.10 g/t | US$5.00 | −US$51,917 |
| Base | 35,000 t | 1.19 g/t | US$3.00 | US$149,479 |
| Upside | 75,000 t | 1.19 g/t | US$2.50 | US$397,813 |

Each also assumes 4% incremental royalty, US$25,000 preparation and US$10,000 software allocation. Those are **assumptions, not observed Perseus costs or an AtlasIQ quotation**. The base protects about 152.76 modeled ounces, with gross value US$301,541 before assumed costs. It does not restore lost throughput. The company values are hindsight inputs; this is an economic what-if, not a historical decision-time result.

Suitable ore access, stockpile capacity, drainage, haul fleet, contractor arrangements, licences, grade variability, recovery changes and attainable preparation time are unverified. Changed processing costs, taxes, financing, working capital and deferred future production need separate assessment. If the gold would have been recovered later, quarterly contribution brought forward is not permanent lifetime savings. The actual-savings and lifetime-savings fields remain null even when the scenario is positive.

## Specific possible decision and missing data

The candidate decision is: **Should the mine bring suitable ore to the mill stockpile before haulage access becomes unreliable, and is doing so worth its incremental cost?** It is not “send a permit” or “reroute automatically.” Site engineering and the operator retain the decision.

| Missing record | Why needed |
|---|---|
| Original site forecasts/warnings with issue and receipt times | Establish whether any usable warning preceded the decision |
| Daily/hourly mine gauges, haul-road condition and exact outage log | Reconcile regional estimates and distinguish weather from operational effects |
| Verified pit/plant locations, haul-road geometry, drainage, access rights | Establish the dependency and feasible safe alternatives |
| Dated suitable ore inventory, assays, blending/recovery limits and stockpile capacity | Check whether higher-grade feed could really be prepared |
| Fleet/contractor capacity and schedules before interruption | Check achievable tonnes before access changed |
| Approved plan and actual mine/mill logs, deferred ore records | Define a valid counterfactual and separate delayed from permanently lost gold |
| Actual incremental haulage/handling, drainage/preparation and carrying costs | Replace illustrative costs with commercial decision data |
| Royalties, realised/hedged sale terms, currency, tax and accounting basis | Calculate net economic value without double counting |
| Fuel/reagent stock and consumption, only if testing a supply shortage | No such shortage was established by this ore-haul case |
| Existing planner alerts, decisions, mitigations and unaffected warning periods | Test added value and false alarms against current practice |

No point-by-point road closure, fuel depletion, permit, alternative-road clearance, precise first alert or total preventable loss has been demonstrated. No suitable warning/non-disruption pair was recovered for a mine-specific false-alarm test. An unaffected press cycle is not evidence of uninterrupted haulage.

## What to say to Craig

“Your October 2023 report describes wet conditions restricting higher-grade ore haulage at Sissingué. I checked the published figures and tested my existing software. It does not yet prove an early warning or historical savings. The app's US$149,000 base example depends on assumed feed and costs. Could a planner help me replace those assumptions with one historical stockpile and haulage decision, and compare it with what the team actually did?”

Ask for a de-identified offline validation dataset, not access to live systems. Fix the cutoff, action, cost basis and success criterion before seeing outcomes. Measure unsupported escalations, false alarms, planner time and validated incremental economics. The next test must show a feasible decision AtlasIQ improves, not merely a large loss associated with bad weather.
