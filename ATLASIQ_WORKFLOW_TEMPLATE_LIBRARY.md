# AtlasIQ workflow template library

10 December 2026. Actual template source: `corridor_lifeline/workflow_templates.py`. Definitions are editable through supported backend validation/version/publication operations; an imported template is not automatically activated or executed.

## Executable foundation template

`mining-continuity-review` — **Mining continuity and human review**:

1. Read an existing saved assessment by ID.
2. Recalculate deterministic resource continuity.
3. Compare its saved hypothetical alternatives.
4. Wait for an explicit human review decision.
5. Persist a JSON artifact containing the execution inputs and recorded node outputs.

This is a saved-scenario workflow, with fictional operations explicitly distinguished from external context. It performs no live weather collection, geographic hazard detection, AI request, supplier confirmation or external action. The canonical demonstration can use96,000L,2,500L/hour,10,000L reserve,48hour delivery,AUD25,000/hour: reserve34.4h, depletion38.4h, interruption9.6h, exposureAUD240,000 under the stated assumptions. An AUD35,000 hypothetical alternative yields AUD205,000 potential avoidance only if it prevents all modeled interruption with no residual/additional costs.

## Twenty target templates: implementation boundary

| Directive target | Current scope |
|---|---|
| 01 Global intelligence ingestion | Not implemented as this workflow template |
| 02 Severe weather monitoring | Existing separate point-weather monitor; not a complete workflow exposure pipeline |
| 03 Transport corridor disruption | Missing PostGIS hazard/corridor workflow |
| 04 Shipment delay intelligence | Missing automatic verified shipment update workflow |
| 05 Critical resource monitoring | Saved-assessment calculation subset only |
| 06 Mine continuity forecast | Implemented calculation subset in foundation template |
| 07 Financial exposure analysis | Existing deterministic calculation subset in foundation template |
| 08 Autonomous AI investigation | Missing LangGraph workflow/checkpoints; existing separate bounded AI integration retained |
| 09 Contingency evaluation | Implemented saved-scenario comparison/review subset |
| 10 Geopolitical supply chain exposure | Missing |
| 11 Supplier disruption monitoring | Missing |
| 12 Cascading disruption analysis | Missing; existing fictional FK graph is not live causal propagation |
| 13 Incident creation/escalation | Missing workflow output executor; separate incident review API retained |
| 14 Incident reassessment | Missing |
| 15 Executive intelligence briefing | JSON artifact subset; full workflow briefing not implemented |
| 16 Data export/report generation | Local JSON artifact subset; other formats/storage absent |
| 17 Source health monitoring | Separate source-health APIs retained; no complete workflow template |
| 18 AI infrastructure health | Separate bounded status/receipt APIs retained; no full workflow template |
| 19 Database/backup monitoring | Separate readiness/backup tooling retained; no complete scheduled workflow |
| 20 Historical knowledge indexing | Missing embeddings/authorized semantic indexing |

These targets are not twenty completed templates. General triggers, recurrence, graph execution and supported template verification are described in the execution API and test report. Unsupported targets must not be silently cloned into apparently operational graphs.
