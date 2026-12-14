# Sissingué: the value of earlier feed preparation

Open **More → Sissingué replay**. The main view answers a financial decision question: if a suitable quantity of higher-grade feed could have been prepositioned before haulage disruption, what quarterly contribution might that have protected, after additional costs?

The calculation is a retrospective what-if. AtlasIQ's ability to detect the risk early enough and the historical availability of suitable feed and haulage are not established. The page makes the action and its commercial conditions explicit. There is no personal meeting instruction in the product.

## Reported basis

Perseus September 2023 quarterly report, pages 6–8, Table 8: https://perseusmining.com/wp-content/uploads/2023/10/FY2023-24-September-Quarterly-Activities-Report.pdf

| Input | Reported value | Use |
|---|---:|---|
| Q3 ore milled | 348,373 tonnes | Upper bound on substituted feed tonnes |
| Q3 processed head grade | 1.04 g/t | Baseline feed quality |
| Prior-quarter blended head grade | 1.19 g/t | Default protected-feed proxy, not a verified Fimbiasso stockpile grade |
| Q3 recovery | 90.5% | Constant recovery assumption anchored to reported result |
| Q3 realised gold price | US$1,974/oz | Assumed sale price for additional ounces |
| Prior / Q3 production | 14,035 / 10,570 oz | 3,465 oz comparison ceiling, not proof the whole gap was avoidable |

Reported total cash-flow swing is context only. It is never added to modeled benefits. No all-in site cost is treated as an incremental processing cost.

## Same tonnes, better feed

The counterfactual substitutes higher-grade ore for lower-grade material; it does not add a second batch of mill throughput. Let T be substituted tonnes, G the protected grade, G0=1.04 g/t, R=0.905, P=1,974 dollars/oz and K=31.1034768 grams per troy ounce:

- Protected ounces = minimum of T × max(G − G0, 0) × R ÷ K and the 3,465 oz comparison ceiling.
- Gross metal value = protected ounces × P.
- Modeled quarterly contribution = gross metal value − assumed incremental royalty − extra handling/haulage cost − preparation cost − allocated AtlasIQ cost.

Incremental processing cost is zero in this simplified model because total milled tonnes do not change. Different feed treatment costs, recovery, dilution, blending, availability, working capital and other changes must be included in the editable incremental costs or assessed separately. Tax and financing are not fully modeled; this is not accounting profit, company cash flow or lifetime project NPV.

## Illustrative scenarios

Royalty is assumed 4% of incremental metal value. Preparation is US$25,000; AtlasIQ allocation is US$10,000, an assumed case cost rather than an actual product price.

| Scenario | Suitable feed | Protected grade | Extra cost / tonne | Gross metal value | Net quarterly contribution |
|---|---:|---:|---:|---:|---:|
| Downside | 10,000 t | 1.10 g/t | US$5.00 | US$34,462 | **−US$51,917** |
| Base | 35,000 t | 1.19 g/t | US$3.00 | US$301,541 | **US$149,479** |
| Upside | 75,000 t | 1.19 g/t | US$2.50 | US$646,159 | **US$397,813** |

These are transparent examples, not confidence bounds, probability estimates or site-validated forecasts. The base requires 35,000 tonnes of suitable feed to be available, moved before disruption, and capable of replacing lower-grade feed. It protects about 152.76 modeled ounces. The model assumes those ounces could be recovered and sold within the quarter at the stated price.

## Timing and feasibility

If the same gold would have been recovered later, much of the benefit represents value brought forward rather than permanent additional gold. This page cannot establish lifetime savings. Additional logistics costs still matter. Exact interruption timing and any attainable warning window remain unknown. Neither rainfall mode automatically earns or proves the modeled value.

The model preserves negative results. Equal/lower protected grade yields no incremental metal value, while entered costs remain. Blank/invalid values are unknown, never zero. The assumed processing-volume and comparison-ounce ceilings remain visible. Breakeven is unavailable when unit contribution cannot cover costs or the comparison cap prevents recovery of fixed costs.

The original NASA regional reconstruction and simulated rainfall walkthrough remain supporting evidence, separate from the financial calculation. The regional series does not establish an actual mine warning or stockpile decision.

## Verification

All 471 Python tests completed successfully (one skipped); 31 frontend checks passed. Eleven targeted Sissingué checks cover financial arithmetic, negative cases, missing and extreme inputs, caps, break-even, financial/rainfall separation, reset/invalidation, actual HTML IDs, local asset routing and authentication. Both JavaScript files pass syntax checks. The normal app entry point serves the financial page and exact bundled assets. Independent source and model/UI review found no remaining blocking findings. Browser-rendered/native-window QA is not claimed by these checks.
