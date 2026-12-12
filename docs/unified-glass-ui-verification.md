# Unified glass interface verification

12 December 2026, Australia/Perth. Implements [the updated founder directive](AtlasIQ_Unified_Glass_UI_Directive.md), written before product changes and copied to Downloads.

## What changed

Both entrypoints now use one `atlas-navigation` web component with the same logo, destinations, current-location state and glass materials. Its Shadow DOM isolates the header from conflicting legacy and office-renderer styles. Root operational pages no longer display the old sidebar; the original buttons remain as hidden internal event hooks, with every feature available in the shared navigation.

`atlas-glass.css` supplies shared colors, system typography, radii, translucent borders, backdrop blur and readable fallbacks. `atlas-operations.css` applies these to the map, sources, operations, continuity, contingency comparisons, reports, workflows, agent settings and assessment tools. The React workspace consumes the same tokens and header, with matching tabs, dialogs and controls. The branded virtual office and task-driven character renderer remain intact.

Native scrolling is retained. The header is sticky and frosted; native smooth scrolling and restrained control transitions respect reduced motion. Reduced transparency and increased contrast use opaque fallbacks where supported. A ResizeObserver records actual header height for correctly positioned mobile map drawers. No wheel/touch hijacking, artificial agent activity or new model/provider request was added.

## Browser route matrix

Actual navigation was exercised through the visible header/menu, rather than checking only URLs or source strings. Each destination rendered exactly one shared header and no old sidebar, with the correct selected destination.

| Destination | Route | Verified behavior |
| --- | --- | --- |
| Overview | `/office/#overview` | Shared navigation, attention list, glass actions |
| Map | `/#command?scope=global` | Shared shell, live map renderer, layer/source drawer |
| Investigations | `/office/#investigations?case=…` | Retained selected case and answer dialog |
| Operations | `/#operations?scope=mine` | Common materials, asset/dependency tools |
| Office | `/office/#office?case=…` | Branded artwork, characters, contained narrow-screen scene |
| Sources | `/#intelligence?scope=global` | Shared shell, provider/forecast panels |
| Continuity | `/#continuity?scope=mine` | Scenario form, calculations and charts |
| Contingencies | `/#resolve?scope=mine` | Comparison and existing human-decision controls |
| Reports | `/#executive?scope=mine` | Common reading surfaces and report tools |
| Workflows | `/#workflows?scope=global` | Editor, node controls and persisted execution view |
| Agent settings | `/#agents?scope=global` | Existing configuration and history controls |
| Assessment tools | `/#investigations?scope=mine` | Existing scenario-specific investigation tools |

The seven secondary destinations were checked at 390, 768, 1280 and 1440 pixels: document width matched the viewport. Primary workspace views and the office were also inspected at narrow widths. The mobile answer dialog stayed within 390 px. At 390 px, the actual header was 109 px high and the map drawer began at 117 px, below the header, with its bottom within the viewport. The 740 px office scene scrolls inside its container rather than widening the page. No broken office images were found.

Back/Forward was verified across Sources/global → Continuity/mine and across office-workspace views, retaining the correct route, scope and case. Direct reload of Agent settings selected Agent settings rather than Map. Review found and corrected scope-triggered extra history entries, workflow query scope, normal sign-in interception and initial direct-link active state.

## Functional checks

An isolated temporary workspace contained explicitly labelled synthetic UI-test data. No real user investigation was edited. Changing synthetic fuel inventory from 96,000 L to 95,000 L and saving produced a server recalculation confirmation. Workflow definition validation, save, publication and execution request worked; the isolated runtime recorded a QUEUED execution and SSE connection. It did not have the separate workflow worker running, so this is not evidence of workflow completion. Existing worker behavior is covered by the backend suite and deployed service separately.

Cross-entrypoint navigation restored the synthetic Chief case, its three missing-input questions and its separate source-identifier defect. The glass answer dialog retained the existing save/resume semantics. The actual answer engine was unchanged in this increment.

## Automated and independent verification

- Full Python suite: **457 tests passed**, 13.943 seconds.
- Combined frontend suite: **54 checks passed**: existing operational checks, 23 Office checks and five new shared-navigation regressions.
- TypeScript and Vite build passed. Existing warnings refer to gateway-served font/shared assets that remain external at build time; the actual gateway served them during browser checks.
- Python compilation, script syntax, OpenAPI drift and the offline LOW/CRITICAL corridor demonstration passed.
- Independent reviewer ran 49 earlier combined frontend checks, seven mining-service tests, TypeScript and real loopback HTTP probes: three shared assets returned 200 with correct MIME before login, root had one shared header and retained hooks, and Office still required authentication.
- No model or external source request was made for these checks. Existing API credentials and allowance policies were not changed.

![Shared glass overview, labelled synthetic UI fixture](screenshots/glass-overview.png)
![Map in the same shell](screenshots/glass-map.png)
![Operations in the same shell](screenshots/glass-operations.png)
![Preserved office](screenshots/glass-office.png)
![Workflow tools in the same shell](screenshots/glass-workflows.png)

## Release boundary

Publish source, compiled office assets, shared assets and updated manifest together; the root gateway allowlist contains the three new static assets. Deploy to the existing Render service without provisioning another service or changing DNS. The Mac client loads the server UI, so this web update needs no new DMG. Login sessions normally reset on deployment.

Native WebKit and authenticated cloud read-back must be verified after deployment. Roll back by redeploying the prior known application revision; this increment introduces no database migration. Apple-inspired styling does not establish Apple signing, notarization or endorsement. Existing source coverage, model budgets and production architecture limitations remain unchanged.
