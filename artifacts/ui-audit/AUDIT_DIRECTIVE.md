# ATLASIQ — MASTER UI/UX COMPLIANCE AUDIT AND VERIFICATION DIRECTIVE

## 1. OBJECTIVE

Act as an independent senior UI/UX auditor, principal frontend engineer, enterprise software architect and quality assurance specialist.

Conduct a comprehensive audit of the current AtlasIQ application against the requirements established in:

- AtlasIQ_Master_UI_Redesign.md
- AtlasIQ_Master_Build_Prompt.md
- AtlasIQ_Master_Technology_Stack.md

The primary objective is to determine whether the original UI redesign specification has genuinely been followed, implemented and integrated into the application.

Do not assume that previous implementation claims are accurate.

Independently verify everything.

## 2. NON-NEGOTIABLE AUDIT RULES

- Read all three master specification files in their entirety.
- Inspect the actual repository and running application.
- Do not rely exclusively on source code inspection.
- Launch the application and inspect every accessible page.
- Use browser automation and screenshots to verify the visual implementation.
- Test actual user interactions.
- Verify frontend-to-backend communication.
- Identify incomplete, broken, outdated or missing functionality.
- Do not fabricate successful tests.
- Do not mark a feature as implemented merely because its component exists.
- Do not mark a feature as functional if it relies exclusively on hardcoded placeholder data.
- Do not confuse visual implementation with functional implementation.
- Do not provide an inflated compliance score.
- Clearly distinguish verified functionality from unverified functionality.

## 3. VISUAL REFERENCE COMPLIANCE

Revisit the original design references:

- Palantir Gotham: https://www.palantir.com/platforms/gotham/
- Palantir Foundry: https://www.palantir.com/platforms/foundry/
- Palantir AIP: https://www.palantir.com/platforms/aip/
- Bloomberg Terminal: https://www.bloomberg.com/professional/products/bloomberg-terminal/
- World Monitor: https://github.com/koala73/worldmonitor
- Anduril Lattice: https://www.anduril.com/lattice/

Evaluate whether AtlasIQ incorporates the intended functional and visual principles of these references without directly copying proprietary branding, interfaces or protected assets.

Assess:

- Information density
- Visual sophistication
- Professional intelligence terminal aesthetic
- Geospatial intelligence capabilities
- Operational situational awareness
- Analytical depth
- Workspace organisation
- Financial visualisation
- AI orchestration visibility
- Operational dependency visualisation
- Real-time system feedback
- Overall enterprise credibility

Determine whether AtlasIQ genuinely resembles a sophisticated operational intelligence environment or still resembles a generic SaaS dashboard.

Provide specific examples supporting your assessment.

## 4. DESIGN SYSTEM AUDIT

Inspect the entire application for consistency.

Verify:

- Centralised design tokens
- Consistent colour palette
- Consistent typography
- Consistent iconography
- Consistent spacing
- Consistent borders
- Consistent panel styling
- Consistent severity indicators
- Consistent data freshness indicators
- Consistent button styling
- Consistent form components
- Consistent table styling
- Consistent chart styling
- Consistent modal windows
- Consistent contextual inspectors
- Consistent loading states
- Consistent error states
- Consistent empty states
- Consistent navigation
- Consistent animations
- Consistent responsive behaviour

Identify every page or component that still uses the previous AtlasIQ interface.

Identify duplicate design systems, legacy stylesheets, conflicting components and inconsistent layouts.

Check whether the interface contains excessive rounded cards, unnecessary whitespace, oversized headings, decorative gradients or generic dashboard templates that conflict with the original design direction.

## 5. GLOBAL APPLICATION SHELL AUDIT

Verify that every implemented page uses the same persistent application shell.

Inspect:

- Global command bar
- Primary navigation rail
- Workspace tabs
- Main operational workspace
- Contextual intelligence inspector
- Bottom operational activity panel
- Global system status bar
- Organisation selector
- Global search
- Command palette
- Notification centre
- User settings

Navigate through every route.

Confirm that no navigation action redirects the user to an outdated interface.

Identify:

- Broken routes
- Dead links
- Missing pages
- Inconsistent navigation
- Duplicate sidebars
- Layout shifts
- Unnecessary page reloads
- Broken browser history
- Incorrect active navigation states

## 6. COMMAND CENTRE AUDIT

Verify that the main AtlasIQ Command Centre satisfies the original specification.

Inspect:

- Interactive geographic workspace
- Global intelligence feed
- Operational threat indicators
- Active incident summaries
- Financial exposure indicators
- Affected shipments
- Supplier dependencies
- Critical resource warnings
- Upcoming disruption forecasts
- Executive intelligence summaries
- AI agent activity
- Operational timelines
- Data source health
- Contextual intelligence inspector

Test whether selecting an event, asset or shipment updates the relevant surrounding panels.

Verify that the dashboard communicates meaningful operational intelligence rather than displaying unrelated metrics.

Determine whether the map is the central operational workspace or merely a decorative dashboard component.

## 7. GEOSPATIAL ENGINE AUDIT

Inspect and test the actual mapping implementation.

Verify:

- Interactive 3D globe where specified
- Functional 2D map mode
- Smooth zooming
- Smooth panning
- Camera rotation
- Geographic search
- Coordinate search
- Asset selection
- Event selection
- Route selection
- Geographic bookmarks
- Layer management
- Weather overlays
- Infrastructure overlays
- Mining site overlays
- Shipment routes
- Supplier locations
- Operational risk zones
- Maritime tracking where available
- Aviation tracking where available
- Fleet tracking where available
- Marker clustering
- Geographic filtering
- Time filtering
- Layer opacity controls
- Map legends
- Source attribution
- Data freshness indicators

Determine whether the map uses genuine geographic data.

Verify that the map is connected to the backend and operational database.

Inspect whether geographic selections retrieve relevant operational records.

Check for:

- Slow map rendering
- Lagging interactions
- Broken overlays
- Incorrect coordinates
- Missing map tiles
- Excessive memory usage
- Unnecessary component rerendering
- WebGL errors
- Broken geographic controls

Test performance on laptop-sized viewports, including a 13-inch MacBook configuration.

## 8. WORKSPACE CUSTOMISATION AUDIT

Verify whether users can:

- Resize panels
- Collapse panels
- Rearrange panels
- Maximise individual panels
- Hide panels
- Restore default layouts
- Save workspace layouts
- Create custom workspaces
- Switch workspace perspectives
- Open multiple workspace tabs
- Detach eligible panels
- Restore saved preferences after restarting the application

Do not mark a workspace feature as implemented if it is only represented by an inactive button.

## 9. PAGE-BY-PAGE AUDIT

Inspect every implemented page and compare it against the original specification.

### Command

- Global Command Centre
- Regional Intelligence
- Executive Overview

### Intelligence

- Global Intelligence
- Weather Intelligence
- Geopolitical Intelligence
- Infrastructure Intelligence
- Maritime Intelligence
- Aviation Intelligence
- News Intelligence

### Operations

- Mining Operations
- Logistics Operations
- Operational Digital Twin
- Assets
- Suppliers
- Shipments
- Transport Corridors
- Critical Resources

### Predictive Intelligence

- Mine Continuity Engine
- Financial Exposure
- Risk Forecasting
- Scenario Modelling
- Dependency Intelligence

### Artificial Intelligence

- AI Command Centre
- Agent Workforce
- Investigation Workspace
- Knowledge Base
- Workflow Builder
- Automation Centre

### Response

- Incident Centre
- Contingency Planning
- Decision Centre
- Alerts
- Operational Reports

### Administration

- Data Sources
- Integrations
- System Health
- Organisation Settings
- User Management
- Security
- Audit Logs

For every page, document:

- Whether the page exists
- Whether it follows the new design system
- Whether it is visually complete
- Whether its controls work
- Whether it communicates with the backend
- Whether it uses real or simulated data
- Whether it meets the original specification
- Missing functionality
- Identified defects
- Required corrective actions

Distinguish intentionally deferred modules from modules incorrectly claimed to be complete.

## 10. AI COMMAND CENTRE AUDIT

Verify the implementation of the AtlasIQ agent workforce:

- Atlas Prime
- Sentinel
- Vanguard
- Navigator
- Supply
- Quant
- Oracle
- Resolve
- Auditor

Inspect:

- Agent status indicators
- Actual agent execution
- Agent task assignments
- Investigation history
- Tool execution history
- Agent permissions
- Agent orchestration
- Workflow execution graphs
- Execution timestamps
- Agent error handling
- Source verification
- Investigation results

Trace displayed agent activity back to actual backend execution records.

Determine whether the agents are genuinely working or whether the interface displays decorative simulated activity.

Verify that the AI can access authorised operational data, intelligence feeds, relevant documents and calculation tools.

If the AI provider has not been configured, verify that the interface clearly communicates this limitation.

Do not classify unconfigured AI functionality as fully operational.

## 11. MINING INTELLIGENCE AUDIT

Verify that the newly agreed mining capabilities have been integrated without removing the original AtlasIQ global intelligence and logistics capabilities.

Inspect:

- Mining Command Centre
- Operational Digital Twin
- Critical Resource Intelligence
- Mine Continuity Engine
- Financial Exposure Engine
- Contingency Intelligence
- Supplier dependency mapping
- Shipment dependency mapping
- Production continuity forecasting
- Mining incident investigations

Test whether a geographic disruption can be connected to a transport corridor, shipment, supplier, critical resource and mining operation.

Verify that the relationships are derived from actual stored operational records.

Do not accept decorative dependency graphs as functional digital twins.

## 12. FINANCIAL AND PREDICTIVE INTERFACE AUDIT

Inspect:

- Inventory depletion charts
- Resource consumption forecasts
- Reserve thresholds
- Replenishment estimates
- Delivery scenarios
- Financial exposure indicators
- Sensitivity analysis
- Scenario comparison charts
- Contingency cost comparisons
- Calculation assumptions
- Forecast uncertainty

Verify that calculations originate from deterministic backend functions.

Check whether changing scenario inputs produces accurate recalculations.

Ensure estimated financial exposure is not presented as an established financial loss.

Verify that historical measurements, forecasts and hypothetical scenarios are visually distinguishable.

## 13. REAL-TIME FUNCTIONALITY AUDIT

Verify whether the application genuinely updates when backend information changes.

Inspect:

- WebSocket or SSE connections
- Intelligence feed updates
- Weather refreshes
- Agent activity updates
- Workflow execution updates
- Incident creation
- Notification delivery
- Resource forecast recalculation
- Financial exposure updates
- Data source health indicators

Test:

- Connection interruptions
- Automatic reconnection
- Stale data handling
- Backend unavailability
- External API failure
- Delayed data
- Missing data

Identify any fake live indicators, artificial activity streams, hardcoded timestamps or misleading system status indicators.

Every real-time claim must be supported by observable system behaviour.

## 14. INTERACTION AND FUNCTIONALITY AUDIT

Test every significant interactive component.

Including:

- Buttons
- Dropdowns
- Filters
- Search fields
- Tabs
- Modals
- Context menus
- Forms
- Date selectors
- Map controls
- Chart controls
- Notification controls
- Workspace controls
- Export controls
- AI investigation controls
- Workflow controls
- Settings

Identify all inactive, broken or misleading interactions.

Verify that actions requiring persistence actually update the backend and remain saved after refreshing the application.

## 15. FRONTEND AND BACKEND INTEGRATION AUDIT

Inspect browser network requests and backend logs.

Verify:

- Correct API endpoints
- Successful API responses
- Authentication
- Authorisation
- Data persistence
- Request validation
- Error handling
- Loading states
- Empty states
- Pagination
- Filtering
- Real-time subscriptions
- Secure credential handling

Identify frontend components that use hardcoded data instead of backend services.

Identify missing API endpoints.

Identify functionality that exists visually but has not been implemented on the backend.

Identify simulated data that has not been explicitly labelled.

## 16. RESPONSIVE DESIGN AUDIT

Capture screenshots and test the application at the following viewport sizes:

- 1280 × 800
- 1440 × 900
- 1920 × 1080
- 2560 × 1440
- 3440 × 1440
- 768 × 1024
- 390 × 844

Inspect:

- Text clipping
- Horizontal overflow
- Broken panels
- Overlapping components
- Unreadable charts
- Navigation usability
- Map visibility
- Panel resizing
- Responsive typography
- Inspector behaviour
- Modal behaviour

Prioritise the professional desktop experience while ensuring smaller devices receive an appropriate adaptive interface.

## 17. PERFORMANCE AUDIT

Measure actual application performance.

Inspect:

- Initial loading time
- Page navigation performance
- Map rendering performance
- Chart rendering performance
- API response times
- Memory consumption
- JavaScript bundle size
- Unnecessary rerendering
- Background polling frequency
- Real-time update performance

Use appropriate browser profiling tools.

Do not invent benchmark results.

Record the testing environment and measurement methodology.

Identify performance bottlenecks and recommend corrective actions.

## 18. ACCESSIBILITY AUDIT

Verify:

- Keyboard navigation
- Visible focus indicators
- Accessible form labels
- Colour contrast
- Screen reader compatibility
- Accessible modal windows
- Semantic HTML
- Reduced-motion preferences
- Accessible charts
- Severity indicators that do not rely exclusively on colour

Evaluate against applicable WCAG 2.2 AA requirements.

Do not claim formal accessibility compliance without sufficient testing.

## 19. SCREENSHOT EVIDENCE

Capture screenshots of every major implemented workspace.

Save evidence in an organised directory such as:

artifacts/ui-audit/screenshots/

Include screenshots of:

- Global Command Centre
- Interactive map
- Intelligence feed
- Mining Command Centre
- Operational Digital Twin
- Mine Continuity Engine
- Financial Exposure Engine
- AI Command Centre
- Agent Workforce
- Investigation Workspace
- Workflow Builder
- Incident Centre
- Executive Intelligence
- Integration Centre
- Responsive layouts

Where possible, capture before-and-after screenshots.

Annotate significant defects and identify their corresponding specification requirements.

Do not use screenshots of external reference platforms as evidence of AtlasIQ implementation.

## 20. COMPLIANCE SCORING FRAMEWORK

Calculate a weighted compliance score using the following categories:

| Category | Weight |
|---|---:|
| Design system consistency | 10% |
| Visual sophistication and reference alignment | 10% |
| Global application shell and navigation | 8% |
| Command Centre | 10% |
| Geospatial engine | 12% |
| Workspace customisation | 5% |
| Mining operational intelligence | 10% |
| AI Command Centre | 10% |
| Frontend and backend integration | 10% |
| Real-time functionality | 5% |
| Performance | 5% |
| Accessibility and responsiveness | 5% |

Total: 100%.

Score individual requirements using:

- 100% — Fully implemented and independently verified
- 75% — Implemented with minor defects
- 50% — Partially implemented
- 25% — Visual implementation only or substantially incomplete
- 0% — Missing, broken or unverified

Report intentionally deferred requirements separately. Do not silently exclude them to inflate the overall specification compliance score.

Provide both:

1. Overall master specification compliance.
2. Compliance against the agreed demonstration scope.

For subjective visual assessments, provide a written justification and screenshot evidence.

A high aggregate score must not override critical functional failures.

## 21. REQUIREMENTS TRACEABILITY MATRIX

Create a comprehensive traceability matrix.

Use the following structure:

| Requirement ID | Specification requirement | Source section | Implementation location | Verification method | Status | Evidence | Required fix |
|---|---|---|---|---|---|---|---|

Assign unique requirement identifiers.

Supported statuses:

- PASS
- PARTIAL
- FAIL
- MISSING
- BLOCKED
- UNVERIFIED
- DEFERRED

Every PASS must be supported by actual verification evidence.

Every FAIL or PARTIAL must include a corrective action.

Every BLOCKED requirement must identify the missing dependency.

## 22. DEFECT CLASSIFICATION

Classify all identified defects.

### P0 — Critical

- Application fails to launch
- Authentication is broken
- Core navigation fails
- Map does not function
- Backend is disconnected
- Fake live functionality
- Exposed credentials
- Critical operational calculations are incorrect

### P1 — High

- Major specification requirements missing
- Significant design inconsistencies
- Broken AI investigations
- Non-functional operational workflows
- Major performance problems
- Missing critical intelligence panels

### P2 — Medium

- Inconsistent components
- Incomplete workspace customisation
- Responsive layout defects
- Missing secondary interactions
- Minor performance issues

### P3 — Low

- Minor spacing inconsistencies
- Typography refinements
- Cosmetic defects
- Minor animation improvements

Provide a prioritised remediation backlog.

## 23. END-TO-END DEMONSTRATION TEST

Execute the complete AtlasIQ mining disruption scenario.

Verify the following sequence:

1. External weather intelligence is received.
2. A geographic disruption is identified.
3. An affected transport corridor is identified.
4. An affected shipment is identified.
5. The associated mining operation is identified.
6. A critical resource dependency is identified.
7. The continuity engine calculates potential depletion.
8. The financial engine calculates potential exposure.
9. Atlas Prime initiates an AI investigation.
10. Relevant agents execute authorised tools.
11. Contingency options are evaluated.
12. Supporting evidence is presented.
13. An incident is created or updated.
14. Management reviews the available options.
15. The decision is recorded.
16. An executive briefing is generated.

Capture evidence for every completed step.

Clearly label synthetic operational data.

Identify exactly where the workflow fails if it cannot be completed.

## 24. AUTOMATED TESTING

Use the existing testing infrastructure where available.

Run appropriate:

- Playwright browser tests
- Vitest frontend tests
- Pytest backend tests
- API integration tests
- Accessibility tests
- Performance tests

Create additional tests for uncovered critical requirements where practical.

Record:

- Tests executed
- Tests passed
- Tests failed
- Tests skipped
- Tests blocked
- Failure reasons

Do not delete or weaken tests merely to obtain a passing result.

## 25. REQUIRED AUDIT DELIVERABLES

Produce the following files:

### ATLASIQ_UI_COMPLIANCE_REPORT.md

Include:

- Executive summary
- Overall compliance score
- Demonstration scope compliance score
- Category-level scores
- Visual reference assessment
- Page-by-page assessment
- Functional verification
- Backend integration assessment
- Performance results
- Accessibility assessment
- Critical defects
- Missing functionality
- Remaining blockers
- Final readiness verdict

### ATLASIQ_REQUIREMENTS_TRACEABILITY.md

Include the complete requirements traceability matrix.

### ATLASIQ_UI_REMEDIATION_PLAN.md

Include:

- Prioritised defects
- Required fixes
- Affected files
- Dependencies
- Proposed implementation approach
- Estimated engineering effort
- Acceptance criteria

### Screenshot evidence

Store actual screenshots and test evidence under:

artifacts/ui-audit/

### Automated test results

Store relevant test logs and reports in the audit directory.

## 26. FINAL READINESS VERDICT

Classify the application as one of the following:

- NOT READY — Core functionality is broken or missing.
- EARLY PROTOTYPE — Basic functionality exists but substantial requirements remain incomplete.
- DEMONSTRATION READY — The agreed demonstration workflow works reliably.
- PILOT READY — Controlled customer use is supported with appropriate safeguards.
- PRODUCTION READY — Production requirements have been independently verified.

Do not classify AtlasIQ as production ready merely because it has a sophisticated interface.

Do not classify AtlasIQ as demonstration ready if the end-to-end demonstration cannot be completed.

## 27. REMEDIATION PHASE

After completing the initial audit:

1. Preserve the initial audit findings.
2. Create a separate remediation branch or appropriate checkpoint.
3. Resolve P0 defects first.
4. Resolve P1 defects next.
5. Address major visual inconsistencies.
6. Remove obsolete interface components where safe.
7. Complete missing functionality within the agreed scope.
8. Retest affected features.
9. Rerun the complete demonstration.
10. Produce an updated compliance report.
11. Compare the initial and final compliance scores.
12. Document all changes and remaining limitations.

Do not introduce unrelated features during remediation.

Do not rewrite functioning components unnecessarily.

Do not make unauthorised production infrastructure changes.

Do not conceal remaining defects.

## 28. FINAL EXECUTION DIRECTIVE

Do not respond with a generic confirmation that the redesign specification has been followed.

Prove it.

Inspect the actual application.

Launch the application.

Navigate through every page.

Compare the implementation against the original UI specification.

Test every critical interaction.

Verify backend communication.

Inspect actual AI execution.

Capture screenshot evidence.

Run automated tests.

Calculate an evidence-based compliance score.

Identify every significant deviation from the original specification.

Fix critical defects and retest.

The objective is to ensure AtlasIQ genuinely delivers the sophisticated, interconnected enterprise operational intelligence environment originally specified.

Begin the audit now.