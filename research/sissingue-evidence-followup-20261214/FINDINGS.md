# Sissingué: follow-up search for the missing evidence

Checked 14 December 2026. This research supplements the existing replay; it does not alter the deployed app or its verdict. No product code, score threshold, or assumed savings has been changed.

## What we found

**A real archived forecast sample is now acquired.** The Open-Meteo Previous Runs API returned HTTP200 with 72 hourly precipitation values for each of three lead offsets (216 values), valid 1–3 July 2023, requested model JMA GSM. This is a stronger lead than the earlier NASA retrospective rainfall reconstruction. The provider describes previous_day1/2/3 as fixed lead offsets and documents JMA archives from 2018. [Provider documentation](https://open-meteo.com/en/docs/previous-runs-api).

The sample covers the same researcher-chosen regional reference as the old study, not a verified mine point. Requested coordinates 10.3666667, −6.2166667 resolve to grid 10.5, −6.0. Units are hourly mm, timezone GMT/UTC. All 216 values are non-null. Three-day-lead daily sums are 3.41, 3.30 and 5.71 mm; these are not measured mine rainfall. The small probe cannot characterize the whole wet quarter or identify an outage.

Each value's nominal lead reference was derived as valid time minus the documented offset. 144 references precede the 1 July cutoff. These references are not verified original model initialization, publication or mine receipt timestamps. Fixed-lead values come from successive runs, not one forecast frozen at the decision time. No values were passed off as observed weather or used to change the application result. See raw response, receipt, normalized CSV and inspection JSON beside this file.

**Public stockpile data exists.** Perseus's company release dated 24 August 2023, Table10 on printed page5, reports Sissingué closing stockpiles at 30 June: low grade403kt at0.66g/t, high grade165kt at1.31g/t, crushed4kt at1.14g/t; total572kt at0.85g/t. These rounded resource estimates do not establish daily usable feed, blending constraints or extra ore that could have been hauled. This corrects an overly broad impression that no public stockpile information exists. The release came after the 1 July cutoff; the 165kt cannot be inserted as a publicly known pre-cutoff inventory or assumed to be additional protected feed. [Original company release](https://wcsecure.weblink.com.au/pdf/PRU/02701183.pdf).

**There was pre-event evidence of the haulage dependency.** Perseus's19April2023 March-quarter report, printed page6, identifies Fimbiasso-to-Sissingué haulage and contractor mobilization delays. It says those delays had subsequently been resolved. This is evidence of a dependency and a previous operational problem, not a weather closure warning for July. [Original report](https://perseusmining.com/wp-content/uploads/2023/04/March-Quarter-Report.pdf).

**A seasonal outlook was located, with limitations.** An ACMAD document states issue date7June2023 and validity June–August/July–September. It explicitly cautions that it covers large areas; its narrative names southern Côte d'Ivoire, not a Sissingué-specific signal. Web retrieval opened its text, but direct acquisition returned404. The AGRHYMET bulletin discusses wetter tendencies in the extreme north; its page is dated23July, another entry6July, after the cutoff. Its extracted cover also contains an inconsistent05/2025 label. An April map preparation date does not prove public availability by1July. These are contextual leads, not a verified road-warning timeline. [ACMAD](https://acmad.org/wp-content/uploads/2019/03/PRESASS_2023_UPDATE_STATEMENT-1.pdf), [AGRHYMET bulletin](https://agrhymet.cilss.int/wp-content/uploads/2023/07/Bulletin_PRESASS_2023EN.pdf), [AGRHYMET dated page](https://agrhymet.cilss.int/2023/07/23/resultats-des-previsions-saisonnieres-pour-les-zones-soudanienne-et-sahelienne-presass-2023/).

## What remains missing

- Exact first haulage restriction, duration, first site awareness and decisions already taken.
- Original run initialization/dissemination times and trustworthy mine/route geometry for the recovered forecast data.
- Dated stockpile movements, accessible grades, approved blend, fleet capacity and preparation time. A June-end aggregate does not answer these.
- Actual incremental haulage, handling, drainage and carrying costs; a valid alternative production schedule.
- Proof of avoidable permanent loss, and an unaffected warning period for false-alarm assessment.

The public September-quarter report, released24October, documents wet-weather ore-haulage impacts. It also says operations recovered after quarter-end and half-year guidance remained unchanged. That makes it unsafe to label the quarterly production difference as permanently lost gold. [Company outcome report](https://perseusmining.com/wp-content/uploads/2023/10/FY2023-24-September-Quarterly-Activities-Report.pdf).

## What to tell Craig

“I found public forecasts and a published stockpile breakdown, so I can now make the evidence pack more specific. What I still cannot show is when a usable warning reached the site, what extra feed could actually have been prepared, or what it would have cost. The financial figure is still a what-if. Could we test one historical stockpile decision against the site's own records?”

## Reproduction and access limits

From repository root:

```sh
/Users/a111/.codex/worktrees/atlasiq-github/atlasiq-corridor-lifeline/.venv/bin/python research/sissingue-evidence-followup-20261214/acquire.py
/Users/a111/.codex/worktrees/atlasiq-github/atlasiq-corridor-lifeline/.venv/bin/python research/sissingue-evidence-followup-20261214/inspect_archive.py
```

Both commands ran successfully. Acquisition recorded one200APIresponse, one404 and one local certificate-validation failure; the original company PDF was separately opened and its table inspected through web research. No certificate validation was disabled. No account was created, paid API called or data purchased. No claim of comprehensive internet coverage. The installed research guidance was used; dedicated Exa/Firecrawl tools were not exposed, so web search, original documents and a direct public API were used. This is an evidence-acquisition follow-up, not a successful new end-to-end historical prediction. Earlier replay inputs and results remain unchanged. Do not rewrite prior receipts or claim a new early warning.
