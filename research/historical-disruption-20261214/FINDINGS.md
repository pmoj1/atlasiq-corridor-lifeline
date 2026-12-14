# Could AtlasIQ have helped with a documented mining disruption?

Research and execution: 14 December 2026, Perth. Local research only; nothing published or deployed.

## Verdict: partial evidence

AtlasIQ can turn a manually supplied regional warning into a review flag and a plain-English draft. This test does **not** establish that it would have warned a miner before disruption, predicted a closure, prevented a shortage or saved money.

The strongest recovered input was a Shire of Ashburton reproduction of BOM advice for Cyclone Veronica, dated 22 March 2019. BHP later documented restricted rail movements and reduced port capacity. The replay's result depends on an unresolved publication-time question:

- At 16:00 AWST on 22 March, **if** the advice was already online, a Pilbara-configured engine returned **WATCH, 30/100, incomplete**.
- At 00:00 AWST on 23 March, chosen conservatively after the page's stated publication date, the same advice was too old for the existing three-hour limit. The engine returned **UNKNOWN, 0/100, incomplete**.
- The unchanged default east–west corridor keywords returned **UNKNOWN, 10/100** even in the conditional early run. AtlasIQ does not automatically know BHP's rail network.

These are observed software results. A working flag is not evidence of a useful new prediction. The original warning already described flood and transport exposure.

## What was inspected

The current GitHub-based checkout is `/Users/a111/.codex/worktrees/atlasiq-github/atlasiq-corridor-lifeline`, local commit `942583d9d57fcea526a46a48b114c5dccd4a17f3`. The Desktop copy has older documentation and substantial existing changes; it was read but not used as the test executable. Applicable AGENTS.md, README.md and agents/STATUS.md were consulted. Product code was not edited.

The tested path is the existing corridor adapter → rule engine → review-draft pipeline (`adapters.py`, `engine.py`, `__main__.py`, `alerts.py`). Its existing public input contracts accept station observations, warning RSS and manually verified rail status. The CLI has no historical-time option for arbitrary input; the research harness calls its existing `run_once(..., now=...)` function. It does not patch that function, its clock, its rules or its adapters.

Other inspected capabilities:

- `roadwatch.assess` requires hourly forecast series at sampled road points. It can prepare an enquiry when thresholds are crossed. A three-day regional rainfall range cannot honestly be converted to hourly forecasts.
- `mining.calculate_continuity` requires actual stock, consumption, timing and cost inputs. The demonstration inventory is fictional and was excluded.
- The app's Chief, model investigation and live collectors are bounded, source-limited systems. This replay starts none of them and makes no paid model call. It does not validate AI reasoning or continuous cloud collection.
- The rerouting screen is explicitly fictional. It cannot validate real alternative routes, issue permits or contact drivers and was excluded.

## Sourced shortlist

See [CASES.md](CASES.md) for publication-time precision, extracts and gaps. All four cases are Australian; none demonstrates customer use of AtlasIQ.

| Candidate | Documented problem | Fit and selection |
|---|---|---|
| BHP WA Iron Ore, Veronica, March 2019 | Flooding constrained rail into Port Hedland after port/rail suspension; BHP estimated 6–8 Mt production impact at the time | Selected: dated government-hosted pre-main-impact warning plus company outcome and an existing warning/rail input contract. Exact closure lead time remains unknown. |
| Rio Tinto Pilbara, Zelia, February 2025 | Ports and trains stopped; loading resumed 15 February | Strong company records, but recovered 13 February release says operations had already stopped. It cannot prove warning before closure. |
| South32 GEMCO, Megan, March 2024 | Wharf damage and suspension of operations | Serious export dependency, but damage occurred late 16 March, before mainland landfall. Recovered FOI material was published later and does not prove public access to its full content beforehand. |
| OZ Minerals Prominent Hill, January 2022 SA floods | Site road access absent about three days and limited for 12; supply and production affected | Best match for eventual supply-continuity validation, but no usable pre-event issue-time forecast and mine inventory/shipment records recovered. |

## Why Veronica was selected

The [council notice](https://www.ashburton.wa.gov.au/news/take-action-now-for-major-flooding-in-parts-of-the-pilbara-districts/262) contains dated forward-looking advice. It is not a monthly observation summary. Its internal issue time is 22 March 2019 14:36; WA local time is inferred from context. The page labels publication as 22 March at midnight, which conflicts with later advice inside it. Midnight is therefore treated as a date placeholder, not a reliable publication clock. No immutable same-day web capture or original BOM RSS archive was recovered. The surviving page could have been edited; its historical content and exact online availability are not cryptographically established.

[BHP's 2 April release, filed at the SEC](https://www.sec.gov/Archives/edgar/data/811809/000119312519095045/d721667d6k.htm), independently establishes the later mining transport impact. [BOM's retrospective](https://www.bom.gov.au/cyclone/history/veronica.shtml) establishes the cyclone and regional flooding. Neither is fed into the advance-input replay.

Selection is for a narrow warning-processing test, not a complete mine supply backtest. Pilbara is chosen from the warning's stated geography; no surveyed track intersection is inferred. A specific BHP mine, train, shipment and affected rail kilometre are unassigned.

## Historical replay and controls

### Decision boundary

Primary conservative decision time: **23 March 2019 00:00 AWST = 22 March 16:00 UTC**, before the main late-weekend coastal impacts described in the warning. This is not known to precede every operational precaution or disruption. The [AIDR incident report, page 46](https://www.aidr.org.au/media/7087/aidr_major-incidents-report_web_2019-08-22.pdf#page=48) says Port Hedland closed from 22 March. We therefore make **no advance port-closure claim**. Exact onset of BHP's affected train movements was not recovered.

Conditional diagnostic time: 22 March 16:00 AWST. This is 84 minutes after the advice's issue time, but online availability by then is an assumption. This result cannot be reported as a successful historical warning.

### Input mapping

[inputs/config.json](inputs/config.json) uses the existing format. Warning and observation maximum age stay at the shipped 180 minutes; rail stays at 1,440. No threshold was extended to make the old warning count.

[inputs/warning-normalized.xml](inputs/warning-normalized.xml) is a **manual, paraphrased research normalization**, not a recovered live feed. It maps the dated advice into the existing RSS contract. The source issue time becomes the channel timestamp because the adapter requires one; it is not claimed to be the original channel publication timestamp. The original council URL remains in the item. This tests consumption of transcribed evidence, not automated historical website ingestion.

[inputs/weather-missing.json](inputs/weather-missing.json) has an empty observation series. No rainfall, including BOM's later measurements, is inserted. [inputs/rail-missing.json](inputs/rail-missing.json) has unknown status and null verification time/source, which intentionally fails validation. No verified open/closed/restricted status is invented. Missing fields produce recorded adapter errors rather than fabricated healthy feeds.

Model inputs contain no later company outcomes, observed storm totals, financial losses, stock levels or fictional deliveries. Source acquisition actually happened in December 2026, recorded in [sources/manifest.json](sources/manifest.json). The application's `fetched_at` uses the supplied replay clock: this is simulated execution time, **not evidence of a fetch in 2019**.

### Commands actually executed

Working directory: the GitHub-based checkout above. Existing `.venv/bin/python` was used, without installations.

```sh
.venv/bin/python research/historical-disruption-20261214/replay.py --out /tmp/atlasiq-historical-replay-20261214
.venv/bin/python research/historical-disruption-20261214/replay.py --out /tmp/atlasiq-historical-replay-20261214-final
.venv/bin/python research/historical-disruption-20261214/replay.py --out /tmp/atlasiq-historical-replay-20261214-reproduced
```

The first run tested three clocks. The final harness added the default-keyword diagnostic and reran into a fresh temporary folder. The third run reproduced all 16 JSON, text/email draft and SQLite files byte for byte. SQLite integrity checks passed for all four histories. Final actual outputs were copied intact to [actual-output/](actual-output/). The harness refuses an existing output destination, imports existing application functions and verifies source-file hashes before and after execution. [code-before.json](code-before.json) records the baseline.

| Actual run | Result | Why |
|---|---|---|
| conservative-date-only | UNKNOWN 0; incomplete | Warning is 9h24m old, beyond 3h; weather absent; rail verification absent |
| conditional-availability | WATCH 30; incomplete | Fresh under assumed availability; regional place-name match; other inputs missing |
| later-stale-check | UNKNOWN 0; incomplete | Same warning 25h24m old; no invented refresh |
| conditional-default-east-west-keywords | UNKNOWN 10; incomplete | Warning is usable conditionally but does not match the default corridor geography |

The warning points are policy weights, not a 30% closure probability. The stale run is **not an all-clear**.

Recorded failures: `empty observation series`; missing rail timestamp causes `'NoneType' object has no attribute 'replace'`; missing stock causes `ValueError: fuel_l must be a finite number`. The raw rail error is technically worded but the data gap remains visible. Exact stdout, parsed feeds, reasons, issues, drafts and SQLite history are retained. No errors have been removed to improve the result.

The hourly road-watch function returned `unknown`, no windows and `draft: null`. Its result retains a generic ECMWF AIFS model label from the existing implementation even with no sites. That label does **not** mean an AIFS forecast was recovered for 2019. No satellite image or hourly forecast entered the test.

## What the comparison shows

**Relevant exposure?** Conditionally yes: the configured engine recognized a Pilbara flood/cyclone warning. Under the conservative timing assumption it retained a data-gap result. It did not establish a particular BHP rail segment was affected.

**Warning time?** No defensible number of hours before rail disruption or port closure can be substantiated. The source forecasts flooding late Saturday into Sunday, but precise online publication and the affected operation's onset are unresolved. Do not turn this into “AtlasIQ gave 24/48 hours of warning.” An archived issue-time numeric forecast for the road-watch calculation was not recovered, so that advance-warning path is untestable.

**Information beyond the public warning?** No new hazard information was demonstrated. AtlasIQ added a repeatable policy score, missing-input list and review draft. Whether this saves a planner time is unmeasured. Its draft attributes the warning to BOM; the actual evidence in this test is a local-government reproduction, as documented here.

**Specific possible decision?** Ask a planner/operator which scheduled trains or critical inbound deliveries depend on the exposed corridor, verify actual service availability and review time-sensitive commitments. The output cannot justify moving a vehicle onto an alternative road, obtaining access permission, or ordering supplies. Operators were already taking precautions; this test cannot show AtlasIQ would have improved their response.

**Required customer records?** Timestamped route and rail dependencies; shipment manifests/ETAs and revisions; stock by essential material; consumption and reserve policies; actual delivery interruption times; operator notices; feasible contingency capacity and costs; the warnings the planner really received and when; and a dated decision log. Financial comparisons need the appropriate currency and customer-approved cost basis. None was supplied here.

**What remains unassessed?** Material shortages, fuel runway, duration of interruption, avoided loss, permit eligibility, reroute safety, automatic collection reliability, agent quality, false-positive rate and predictive accuracy. BHP's preliminary production estimate is an outcome, not an input or an amount AtlasIQ could have saved.

## False alarms and selection bias

A targeted check found the [23 January 2019 DFES preparation warning](https://news.dfes.wa.gov.au/media-releases-feature-stories/prepare-now-as-cyclone-approaches-kimberley-and-pilbara-coast/) before Cyclone Riley and a [BOM retrospective](https://www.bom.gov.au/cyclone/history/Riley.shtml) saying it remained offshore. However, BOM also records offshore industry impacts. A [29 January trade report](https://www.offshore-energy.biz/2019/01/29/australia-port-of-dampier-resumes-ops-as-cyclone-riley-passes) attributes no shipping impact at Port Hedland to the port authority, while Dampier resumed in stages. The original port-authority notice and BHP train/site outcome were not recovered. Riley is therefore a possible negative-control lead, not verified proof of an unaffected mine supply chain. The DFES page has a date but no issue clock; no timestamp was invented for an additional replay. No comparable warning plus reliable mine-level non-disruption outcome pair was recovered in this bounded search. Lack of a press release is not proof of no disruption. The stale and default-keyword diagnostics test code behavior, not false alarms. The cases were selected because known disruptions occurred; this introduces outcome-selection bias. One case cannot estimate sensitivity, specificity, calibration or accuracy.

A stronger study should predefine a corridor and sample all warning periods over a fixed season, including unaffected periods, using operator movement records and original forecast/notice issue times. The test cutoff, thresholds and decision criterion should be fixed before reading the outcomes.

## Next customer validation step

Ask Craig for an introduction to one logistics planner willing to share a de-identified historical delivery and decision log, plus a similar unaffected warning period. Agree on one task: “Using only the information available that morning, identify which delivery needs a human review.” Compare the unchanged app with the planner's existing warning process. Measure correct escalations, false alarms, unsupported claims and time needed. Do this offline before connecting operational systems or proposing a paid pilot.

A meeting-safe statement is: “I tested the existing rules against a real warning and kept the missing records visible. The software can organize a review, but I haven't proved earlier warning or better decisions. I'd like to test one real planning task against what your team already does.”
