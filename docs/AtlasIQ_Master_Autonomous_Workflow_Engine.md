# ATLASIQ — MASTER AUTONOMOUS WORKFLOW ENGINE, AI ORCHESTRATION AND VISUAL EXECUTION INFRASTRUCTURE DIRECTIVE

## 1. PRIMARY ENGINEERING OBJECTIVE

Act as a principal software architect, senior backend engineer, distributed systems engineer, AI orchestration engineer, data engineer, frontend engineer, geospatial intelligence engineer, DevOps engineer and enterprise automation specialist.

Design, implement, integrate and verify the complete AtlasIQ workflow infrastructure.

AtlasIQ must become an always-on operational intelligence system capable of continuously collecting information, processing data, identifying operational exposure, triggering investigations, coordinating specialised AI agents, calculating potential consequences, evaluating contingency options and presenting evidence-backed intelligence to authorised decision-makers.

The platform must continue operating independently of the frontend.

Closing the browser, logging out or switching off the user's personal computer must not terminate scheduled monitoring or hosted workflow execution.

The application must not rely on simulated AI activity, decorative workflow graphs, static dashboards or fabricated execution logs.

Every visible workflow execution must correspond to an actual backend execution.

Every visible agent state must correspond to an actual recorded state.

Every analytical output must originate from a legitimate data source, stored operational record, deterministic calculation or clearly identified AI-generated interpretation.

## 2. PRESERVE THE ORIGINAL ATLASIQ VISION

Read all existing AtlasIQ master specifications before implementation.

Preserve the original product architecture:

- Global intelligence.
- Geopolitical intelligence.
- Weather intelligence.
- Geographic intelligence.
- Logistics intelligence.
- Maritime intelligence.
- Aviation intelligence.
- Infrastructure intelligence.
- Supply chain intelligence.
- Predictive intelligence.
- Operational intelligence.
- AI-powered investigations.
- Financial exposure analysis.
- Workflow automation.

Mining is the first commercial industry vertical.

Do not remove the broader global intelligence architecture.

Build reusable workflow primitives that can eventually support mining, logistics, agriculture, energy, infrastructure and other industries.

Mining-specific workflows should be implemented as domain-specific workflow templates using shared intelligence infrastructure.

## 3. REQUIRED SOFTWARE ARCHITECTURE

Audit the existing repository before introducing additional dependencies.

Use the approved AtlasIQ technology stack and retain justified compatible alternatives.

### Frontend infrastructure

- React.
- TypeScript.
- Vite.
- Tailwind CSS.
- Radix UI.
- Lucide Icons.
- React Flow using the appropriate @xyflow/react package.
- Apache ECharts.
- TanStack Query.
- TanStack Table.
- Zustand.
- Dockview.
- Motion.

### Backend infrastructure

- Python.
- FastAPI.
- Uvicorn.
- Pydantic.
- SQLAlchemy.
- Alembic.
- psycopg.
- HTTPX.

### Workflow execution infrastructure

- Celery.
- Celery Beat.
- Redis.
- PostgreSQL.
- Persistent workflow execution state.
- Durable workflow event records.
- Controlled workflow node executor.
- Transactional event publication.
- Idempotent task execution.

### AI orchestration infrastructure

- LangGraph.
- Configurable OpenAI SDK or compatible model provider.
- Persistent LangGraph checkpoints.
- Structured tool calling.
- Structured model outputs.
- pgvector where semantic retrieval is required.
- Langfuse or an approved observability alternative.

### Geographic infrastructure

- Mapbox GL JS or approved existing MapLibre implementation.
- deck.gl.
- PostGIS.
- Turf.js.
- H3 where justified.

### Data processing infrastructure

- Polars.
- Pandas where required.
- NumPy.
- PyArrow.

### Export infrastructure

- XlsxWriter.
- ReportLab.
- CSV.
- JSON.
- GeoJSON.
- Parquet.
- S3-compatible storage where required.

### Real-time infrastructure

- Server-Sent Events or WebSockets.
- Persistent event history.
- Reconnection support.
- Missed-event recovery.

### Deployment infrastructure

- Docker.
- Docker Compose.
- Hosted Linux infrastructure.
- Coolify where configured.
- Cloudflare where configured.
- GitHub Actions.

### Observability infrastructure

- Prometheus.
- Grafana.
- Langfuse.
- Sentry.
- Structured application logs.

### Testing infrastructure

- Pytest.
- Vitest.
- Playwright.
- Integration testing.
- Workflow replay testing.
- Failure recovery testing.
- Security testing.

Do not install multiple competing orchestration engines without architectural justification.

Celery should execute background jobs.

LangGraph should coordinate AI investigations.

The AtlasIQ Workflow Engine should manage durable business workflow state.

React Flow should visualise and configure workflows.

Redis should support task delivery and appropriate temporary state.

PostgreSQL should remain the authoritative source of persistent workflow execution records.

Do not treat Redis or Celery alone as a complete durable workflow engine.

Evaluate Temporal only if workflow durability, complexity or scale eventually justifies replacing the proposed execution architecture. Do not introduce it as a redundant second engine.

## 4. SYSTEM ARCHITECTURE

Implement the following logical architecture:

External Intelligence Sources
    ↓
Data Ingestion Services
    ↓
Validation and Normalisation
    ↓
Persistent Intelligence Database
    ↓
Event Publication
    ↓
Workflow Trigger Engine
    ↓
Workflow Execution Coordinator
    ↓
Background Task Queue
    ↓
Deterministic Analytical Services
    ↓
AI Investigation Orchestration
    ↓
Evidence Verification
    ↓
Operational Incident Management
    ↓
Human Decision and Approval
    ↓
Dashboard Updates and Reports

The architecture must support both scheduled and event-driven execution.

The frontend must communicate through documented backend APIs.

The frontend must not be responsible for executing authoritative operational workflows.

## 5. CORE WORKFLOW ENGINE

Create a dedicated AtlasIQ Workflow Engine.

The engine must support:

- Workflow creation.
- Workflow configuration.
- Workflow validation.
- Workflow versioning.
- Workflow publication.
- Workflow activation.
- Workflow deactivation.
- Manual execution.
- Scheduled execution.
- Event-driven execution.
- Conditional execution.
- Parallel execution.
- Sequential execution.
- Dependency management.
- Delayed execution.
- Human approval checkpoints.
- Workflow cancellation.
- Safe workflow retries.
- Execution recovery.
- Historical execution inspection.
- Execution replay in an isolated environment.
- Workflow output persistence.
- Workflow execution auditing.

Separate workflow definitions from workflow execution instances.

A workflow definition describes what should happen.

A workflow execution records what actually happened.

Never overwrite historical execution records when a workflow definition changes.

## 6. WORKFLOW DATA MODEL

Implement persistent database models for:

- WorkflowDefinition.
- WorkflowVersion.
- WorkflowNode.
- WorkflowEdge.
- WorkflowTrigger.
- WorkflowSchedule.
- WorkflowExecution.
- WorkflowNodeExecution.
- WorkflowExecutionEvent.
- WorkflowVariable.
- WorkflowArtifact.
- WorkflowApproval.
- WorkflowRetry.
- WorkflowFailure.
- WorkflowPermission.
- WorkflowAuditRecord.

Every workflow must include:

- Unique workflow identifier.
- Organisation identifier.
- Workflow name.
- Workflow description.
- Workflow category.
- Workflow version.
- Workflow status.
- Workflow owner.
- Creation timestamp.
- Modification timestamp.
- Trigger configuration.
- Node definitions.
- Edge definitions.
- Input schema.
- Output schema.
- Permission requirements.
- Execution limits.
- Retry policy.
- Timeout policy.
- Cost limits where applicable.

Every workflow execution must include:

- Unique execution identifier.
- Workflow identifier.
- Workflow version.
- Organisation identifier.
- Correlation identifier.
- Triggering event identifier.
- Execution status.
- Execution start timestamp.
- Execution completion timestamp.
- Execution duration.
- Current execution stage.
- Input data references.
- Output data references.
- Error records.
- Retry records.
- Approval records.
- Generated artifacts.
- AI usage where applicable.

Every node execution must include:

- Node identifier.
- Workflow execution identifier.
- Execution attempt number.
- Node execution status.
- Start timestamp.
- Completion timestamp.
- Input references.
- Output references.
- Execution duration.
- Error classification.
- Retry information.
- Tool invocation references.
- Evidence references.

Use database constraints and transactions to maintain execution integrity.

## 7. WORKFLOW DEFINITION FORMAT

Implement a versioned JSON-compatible workflow definition schema.

The schema should contain:

- Metadata.
- Triggers.
- Nodes.
- Edges.
- Variables.
- Input definitions.
- Output definitions.
- Execution policy.
- Error policy.
- Permission policy.
- Approval policy.

Example conceptual structure:

```json
{
  "name": "Mining Fuel Disruption Intelligence",
  "version": 1,
  "trigger": {
    "type": "event",
    "event_type": "route.exposure_detected"
  },
  "nodes": [
    {
      "id": "shipment_lookup",
      "type": "data.shipment_lookup"
    },
    {
      "id": "continuity",
      "type": "analytics.resource_continuity"
    },
    {
      "id": "financial",
      "type": "analytics.financial_exposure"
    },
    {
      "id": "investigation",
      "type": "ai.investigation"
    },
    {
      "id": "approval",
      "type": "control.human_approval"
    }
  ],
  "edges": [
    {
      "source": "shipment_lookup",
      "target": "continuity"
    },
    {
      "source": "continuity",
      "target": "financial"
    },
    {
      "source": "financial",
      "target": "investigation"
    },
    {
      "source": "investigation",
      "target": "approval"
    }
  ]
}
```

This is an illustrative definition, not a complete production schema.

Implement strict validation through Pydantic.

Reject invalid node types, incompatible data contracts, unauthorised tools, invalid connections and unsupported execution structures.

Do not allow arbitrary Python, JavaScript or shell execution through user-created workflow definitions.

## 8. WORKFLOW STATE MACHINE

Implement explicit workflow execution states:

- CREATED
- VALIDATING
- SCHEDULED
- QUEUED
- RUNNING
- WAITING_FOR_DEPENDENCY
- WAITING_FOR_APPROVAL
- PAUSED
- RETRYING
- COMPLETED
- FAILED
- CANCELLED
- TIMED_OUT

Implement explicit node execution states:

- PENDING
- READY
- QUEUED
- RUNNING
- RETRIEVING_DATA
- EXECUTING_TOOL
- WAITING
- WAITING_FOR_APPROVAL
- RETRYING
- COMPLETED
- SKIPPED
- FAILED
- CANCELLED

Validate state transitions.

Do not allow invalid state transitions.

Persist every meaningful transition.

Use actual state transitions to drive frontend execution visualisation.

Implement transactional updates so concurrent workers cannot incorrectly execute the same node.

## 9. WORKFLOW TRIGGER ENGINE

Create a configurable trigger engine.

### Scheduled triggers

Support:

- Fixed intervals.
- Cron-compatible schedules.
- Daily schedules.
- Weekly schedules.
- Monthly schedules.
- Time-zone-aware schedules.
- Customer-defined monitoring windows.

### Event triggers

Support events such as:

- intelligence.received
- intelligence.normalised
- weather.warning_detected
- weather.forecast_updated
- hazard.detected
- infrastructure.disrupted
- road.closed
- route.exposure_detected
- shipment.delayed
- shipment.updated
- supplier.disruption_detected
- inventory.updated
- consumption.updated
- resource.reserve_breach_predicted
- resource.depletion_predicted
- financial.threshold_exceeded
- investigation.completed
- incident.created
- incident.updated
- approval.requested
- approval.completed
- data_source.failed
- data_source.recovered
- export.requested

### Manual triggers

Allow authorised users to:

- Run an investigation.
- Execute a workflow.
- Recalculate an operational forecast.
- Evaluate a contingency.
- Generate a report.
- Export an analytical dataset.

### External triggers

Support authenticated webhooks for approved external systems.

Validate webhook signatures where supported.

Implement replay protection, rate limiting, schema validation and appropriate access controls.

Do not expose unrestricted workflow execution endpoints.

## 10. WORKFLOW NODE REGISTRY

Create a central registry of approved node types.

Every node type must define:

- Unique type identifier.
- Display name.
- Description.
- Category.
- Input schema.
- Output schema.
- Configuration schema.
- Execution handler.
- Permission requirements.
- Timeout policy.
- Retry policy.
- Idempotency behaviour.
- Cost implications.
- Side-effect classification.
- Visual representation.
- Supported version.

The frontend node palette must retrieve supported node definitions from the backend.

Do not hardcode a frontend node library that contains unsupported execution types.

## 11. TRIGGER NODE LIBRARY

Implement:

- Manual Trigger.
- Schedule Trigger.
- Weather Event Trigger.
- Global Intelligence Trigger.
- Infrastructure Disruption Trigger.
- Shipment Update Trigger.
- Inventory Update Trigger.
- Resource Threshold Trigger.
- Financial Threshold Trigger.
- Incident Trigger.
- Authenticated Webhook Trigger.

Each trigger must expose relevant configuration controls.

## 12. DATA INGESTION NODE LIBRARY

Implement:

- Weather API Retrieval.
- Weather Warning Retrieval.
- News Retrieval.
- Geopolitical Intelligence Retrieval.
- Infrastructure Intelligence Retrieval.
- Road Disruption Retrieval.
- Wildfire Intelligence Retrieval.
- Earthquake Intelligence Retrieval.
- Maritime Intelligence Retrieval.
- Aviation Intelligence Retrieval.
- Customer Operational Data Retrieval.
- Supplier Record Retrieval.
- Shipment Record Retrieval.
- Inventory Record Retrieval.
- Consumption Record Retrieval.
- Financial Assumption Retrieval.
- Operational Document Retrieval.

Only enable integrations that have been implemented and configured.

Identify missing credentials, unavailable coverage and licensing restrictions.

Do not fabricate successful provider responses.

## 13. DATA PROCESSING NODE LIBRARY

Implement:

- Schema Validation.
- Data Normalisation.
- Data Cleaning.
- Deduplication.
- Data Filtering.
- Data Aggregation.
- Data Transformation.
- Unit Conversion.
- Timestamp Conversion.
- Geographic Enrichment.
- Entity Resolution.
- Data Quality Assessment.
- Source Attribution.
- Database Persistence.

Use appropriate deterministic processing services.

Do not use AI for basic data transformations that conventional software can perform reliably.

## 14. GEOSPATIAL NODE LIBRARY

Implement:

- Geographic Proximity Analysis.
- Point-in-Polygon Analysis.
- Route Intersection Analysis.
- Hazard Exposure Analysis.
- Mining Site Exposure Analysis.
- Infrastructure Exposure Analysis.
- Shipment Exposure Analysis.
- Geographic Risk Aggregation.
- Regional Intelligence Filtering.
- Geographic Asset Retrieval.

Use PostGIS for authoritative spatial analysis.

Return structured geographic outputs.

Include relevant geometry references, timestamps, data sources and uncertainty.

## 15. OPERATIONAL ANALYTICS NODE LIBRARY

Implement:

- Operational Dependency Traversal.
- Supplier Dependency Analysis.
- Shipment Dependency Analysis.
- Critical Resource Identification.
- Inventory Forecast.
- Consumption Forecast.
- Reserve Breach Calculation.
- Physical Depletion Calculation.
- Replenishment Forecast.
- Operational Interruption Calculation.
- Financial Exposure Calculation.
- Contingency Cost Calculation.
- Scenario Comparison.
- Sensitivity Analysis.
- Risk Classification.
- Operational Impact Assessment.

Every calculation must be deterministic, testable and independently verifiable.

## 16. AI NODE LIBRARY

Implement:

- Atlas Prime Orchestrator.
- Sentinel Environmental Analysis.
- Vanguard Geopolitical Analysis.
- Navigator Logistics Analysis.
- Supply Critical Resource Analysis.
- Quant Financial Interpretation.
- Oracle Predictive Analysis.
- Resolve Contingency Analysis.
- Auditor Evidence Verification.
- Structured Intelligence Summary.
- Executive Briefing Generation.
- Document Evidence Retrieval.
- Historical Investigation Retrieval.

Each AI node must define its permitted tools, output schema, model configuration, execution limits and evidence requirements.

## 17. CONTROL NODE LIBRARY

Implement:

- Conditional Branch.
- Switch.
- Parallel Split.
- Parallel Join.
- Sequential Execution.
- Wait.
- Wait for Event.
- Timeout.
- Retry.
- Human Approval.
- Error Handler.
- Terminate Workflow.
- Bounded Iteration where justified.

Implement explicit join behaviour.

Define whether a join waits for all branches, any successful branch or a specified completion condition.

Do not permit uncontrolled loops.

Enforce maximum execution depth and iteration limits.

## 18. OUTPUT NODE LIBRARY

Implement:

- Create Incident.
- Update Incident.
- Create Notification.
- Update Operational Forecast.
- Update Financial Exposure.
- Publish Dashboard Event.
- Generate Executive Briefing.
- Generate PDF Report.
- Generate Excel Report.
- Generate CSV Export.
- Generate JSON Export.
- Generate GeoJSON Export.
- Generate Parquet Export.
- Request Management Approval.
- Send Approved External Notification.

Classify output nodes according to their operational side effects.

Require appropriate permissions and approval before consequential external actions.

## 19. VISUAL WORKFLOW STUDIO

Create a dedicated AtlasIQ Workflow Studio using React Flow.

The workspace must resemble a professional enterprise automation and intelligence engineering environment.

### Main layout

Implement:

- Top workflow toolbar.
- Left node library.
- Central interactive workflow canvas.
- Right configuration inspector.
- Bottom execution and debugging panel.
- Workflow navigation tabs.
- Workflow status indicator.
- Workflow version selector.
- Execution history selector.

### Canvas capabilities

Support:

- Drag-and-drop nodes.
- Node connections.
- Multi-node selection.
- Node grouping.
- Node duplication.
- Node deletion.
- Copy and paste.
- Zoom.
- Pan.
- Fit to view.
- Minimap.
- Automatic layout.
- Manual layout.
- Snap to grid.
- Collapsible workflow groups.
- Workflow annotations.
- Full-screen canvas.
- Undo and redo.

Persist workflow layout separately from execution logic where appropriate.

### Node appearance

Each node must display:

- Node icon.
- Node name.
- Node category.
- Execution status.
- Input connection ports.
- Output connection ports.
- Configuration status.
- Validation errors.
- Last execution duration where applicable.

Use a consistent visual design system.

Do not make the canvas excessively colourful or visually cluttered.

## 20. WORKFLOW NODE INSPECTOR

Selecting a workflow node must open a contextual inspector.

The inspector should contain:

- General configuration.
- Input configuration.
- Output configuration.
- Data mapping.
- Execution settings.
- Retry settings.
- Timeout settings.
- Permissions.
- Error handling.
- Test execution.
- Execution history.

During a completed or active execution, display:

- Actual node inputs.
- Actual node outputs.
- Execution start time.
- Execution completion time.
- Execution duration.
- Retry attempts.
- Error messages.
- Evidence references.
- Associated database records.
- Generated artifacts.
- AI usage where applicable.

Redact secrets and sensitive information.

Do not expose unrestricted internal model reasoning.

## 21. WORKFLOW DATA MAPPING

Implement structured data mapping between nodes.

Allow downstream nodes to reference approved outputs from upstream nodes.

Support:

- Field selection.
- Structured object mapping.
- Array mapping.
- Default values.
- Required field validation.
- Type conversion.
- Conditional expressions.
- Approved comparison operators.
- Variable references.

Use a restricted expression system.

Do not evaluate arbitrary user-provided code.

Validate data mappings before workflow publication.

Display mapping errors visually.

## 22. WORKFLOW VERSION CONTROL

Implement draft and published workflow versions.

Users must be able to:

- Create a draft.
- Modify a draft.
- Validate a draft.
- Publish a version.
- Activate a published version.
- Deactivate a published version.
- Duplicate a version.
- Compare versions.
- Restore a previous version through a new publication.

Active executions must remain associated with the workflow version they started with.

Do not modify a running execution's definition when a user edits a workflow.

## 23. WORKFLOW EXECUTION VISUALISATION

Connect React Flow to actual backend execution events.

When a workflow executes:

- Highlight queued nodes.
- Highlight running nodes.
- Animate active connections where meaningful.
- Display completed nodes.
- Display failed nodes.
- Display skipped branches.
- Display parallel execution.
- Display waiting dependencies.
- Display human approval checkpoints.
- Display retries.

Every animation must correspond to a recorded execution state.

Do not randomly animate edges.

Do not create artificial execution progress.

An idle workflow must appear idle.

A failed workflow must visibly communicate failure.

## 24. WORKFLOW EXECUTION TIMELINE

Create an interactive chronological execution timeline.

Display:

- Trigger received.
- Workflow queued.
- Workflow started.
- Node started.
- Data retrieved.
- Calculation completed.
- Tool invoked.
- Agent started.
- Agent completed.
- Approval requested.
- Approval received.
- Retry initiated.
- Error detected.
- Workflow completed.

Support historical execution playback.

Playback must reconstruct the recorded execution sequence.

Historical playback must not re-execute external actions.

## 25. WORKFLOW EXECUTION BACKEND

Implement the execution coordinator as a persistent state-driven service.

When a workflow starts:

1. Validate the workflow version.
2. Validate the triggering input.
3. Verify permissions.
4. Create a persistent execution record.
5. Determine eligible initial nodes.
6. Queue eligible nodes.
7. Execute nodes through registered handlers.
8. Persist node results.
9. Evaluate downstream dependencies.
10. Queue newly eligible nodes.
11. Process conditional branches.
12. Process parallel joins.
13. Persist execution events.
14. Handle failures.
15. Complete the workflow when termination conditions are satisfied.

Use database transactions and concurrency controls.

Implement unique execution identifiers and idempotency keys.

Use durable event publication, such as a transactional outbox pattern, where appropriate.

Do not rely exclusively on transient in-memory execution state.

## 26. CELERY WORKER ARCHITECTURE

Create appropriate worker queues.

Suggested queue categories:

- intelligence_ingestion
- data_processing
- geospatial_analysis
- operational_analysis
- financial_analysis
- ai_investigations
- workflow_execution
- report_generation
- data_exports
- notifications
- maintenance

Configure worker concurrency according to available resources.

Separate long-running AI tasks from latency-sensitive monitoring tasks.

Implement:

- Task timeouts.
- Retry limits.
- Exponential backoff.
- Task acknowledgements.
- Worker health checks.
- Queue monitoring.
- Execution logging.
- Failed-task recovery.
- Idempotent processing.

Do not assume task delivery guarantees exactly-once execution.

Design tasks to tolerate duplicate delivery.

## 27. CELERY BEAT SCHEDULER

Implement configurable scheduled workflows.

Use Celery Beat or an approved compatible scheduler.

Ensure only the intended scheduler instance publishes a particular schedule.

Prevent duplicate scheduled executions.

Persist schedule configuration.

Support organisation-specific schedules.

Allow authorised users to enable or disable schedules.

Expose actual schedule information in the frontend:

- Last scheduled execution.
- Last successful execution.
- Next scheduled execution.
- Schedule status.
- Recent failures.
- Average execution duration.
- Current backlog.

## 28. EVENT BUS AND EVENT CONTRACTS

Implement a consistent internal event architecture.

Every event should contain:

- Event identifier.
- Event type.
- Schema version.
- Organisation identifier where applicable.
- Source service.
- Timestamp.
- Correlation identifier.
- Causation identifier where applicable.
- Entity references.
- Payload.
- Data classification.
- Evidence references.

Persist significant operational events.

Implement deduplication.

Handle delayed and out-of-order events.

Do not assume every external event arrives in chronological order.

Support safe event replay in isolated testing environments.

## 29. CONTINUOUS INTELLIGENCE MONITORING

Implement background workflows that operate continuously.

Suggested initial monitoring cadence:

- System health: every minute.
- Weather forecasts: every 15 minutes.
- Global news: every 5–15 minutes.
- Infrastructure disruptions: every 5–15 minutes.
- Geopolitical intelligence: every 15–30 minutes.
- Shipment monitoring: every 5 minutes where supported.
- Maritime monitoring: provider-dependent.
- Aviation monitoring: provider-dependent.
- Critical resource monitoring: event-driven.
- Continuity recalculation: event-driven.
- Financial exposure recalculation: event-driven.
- AI investigations: significant-event-driven.
- Executive briefings: daily and on significant incidents.

Make monitoring schedules configurable.

Respect external provider rate limits, commercial usage rights and data update frequencies.

Continuous monitoring must not mean continuously generating unnecessary AI responses.

## 30. ATLASIQ AI ORCHESTRATION

Use LangGraph to implement specialised AI investigation graphs.

Atlas Prime must coordinate the relevant AI workforce.

Implement:

- Investigation planning.
- Agent selection.
- Structured task delegation.
- Parallel agent execution.
- Sequential dependencies.
- Shared investigation state.
- Persistent checkpoints.
- Tool execution.
- Evidence retrieval.
- Output validation.
- Conditional escalation.
- Human approval.
- Final investigation synthesis.

Use a common configurable model provider where appropriate.

Do not deploy nine independent model servers merely because AtlasIQ has nine logical agent roles.

## 31. ATLAS PRIME ORCHESTRATOR

Atlas Prime is responsible for coordinating investigations.

Inputs may include:

- Triggering intelligence event.
- Affected geographic entities.
- Affected operational entities.
- Existing incidents.
- Operational risk classification.
- Relevant customer records.
- Investigation objectives.

Atlas Prime must:

1. Determine whether the event warrants AI investigation.
2. Retrieve relevant existing investigation context.
3. Identify required analytical services.
4. Select relevant specialised agents.
5. Delegate bounded tasks.
6. Collect structured results.
7. Identify missing information.
8. Request verification.
9. Consolidate evidence-backed findings.
10. Escalate appropriate operational risks.

Atlas Prime must not invoke every agent for every event.

Select only relevant agents.

## 32. SENTINEL — ENVIRONMENTAL INTELLIGENCE

Implement Sentinel workflows for:

- Severe weather monitoring.
- Forecast interpretation.
- Environmental hazard investigation.
- Cyclone-related operational exposure.
- Flood-related infrastructure exposure.
- Wildfire-related disruption.
- Weather-related shipment delays.
- Environmental risk changes.

Sentinel must retrieve actual source records and geographic calculations.

Its outputs must distinguish observations, forecasts and interpretations.

## 33. VANGUARD — GEOPOLITICAL INTELLIGENCE

Implement Vanguard workflows for:

- Political instability monitoring.
- Regulatory change analysis.
- Trade disruption analysis.
- Sanctions-related operational exposure where applicable.
- Border disruption analysis.
- Regional supply chain risk.
- Geopolitical event relevance.

Vanguard must identify the operational connection between external developments and customer dependencies.

Do not assign precise geopolitical risk scores without an established methodology.

## 34. NAVIGATOR — LOGISTICS INTELLIGENCE

Implement Navigator workflows for:

- Shipment delay investigation.
- Route exposure analysis.
- Road closure analysis.
- Transport corridor monitoring.
- Supplier-to-site transport dependency analysis.
- Maritime disruption analysis.
- Aviation disruption analysis where relevant.
- Alternative route evaluation.

Use verified route information and actual shipment records.

Do not invent vehicle positions or supplier delivery commitments.

## 35. SUPPLY — CRITICAL RESOURCE INTELLIGENCE

Implement Supply workflows for:

- Fuel inventory monitoring.
- Water inventory monitoring.
- Processing chemical monitoring.
- Critical spare parts monitoring.
- Consumption analysis.
- Replenishment monitoring.
- Reserve breach forecasting.
- Stockout investigation.
- Supplier dependency analysis.

Supply must invoke deterministic continuity calculation tools.

Do not allow the AI model to invent inventory values.

## 36. QUANT — FINANCIAL INTELLIGENCE

Implement Quant workflows for:

- Financial exposure interpretation.
- Operational interruption cost analysis.
- Contingency cost comparison.
- Cost sensitivity analysis.
- Residual exposure analysis.
- Potential cost avoidance analysis.

Quant must retrieve approved financial assumptions.

Quant must use tested backend financial calculations.

Clearly distinguish estimated exposure from realised financial loss.

## 37. ORACLE — PREDICTIVE INTELLIGENCE

Implement Oracle workflows for:

- Emerging disruption investigation.
- Historical event comparison.
- Operational risk trend analysis.
- Forecast interpretation.
- Cascading disruption scenarios.
- Forecast uncertainty assessment.

Do not fabricate predictive accuracy.

Do not invent statistical confidence intervals.

Use statistical or deterministic forecasting methods where appropriate.

## 38. RESOLVE — CONTINGENCY INTELLIGENCE

Implement Resolve workflows for:

- Alternative supplier evaluation.
- Rerouting evaluation.
- Expediting evaluation.
- Consumption reduction evaluation.
- Temporary production adjustment evaluation.
- Alternative inventory allocation.
- Scenario comparison.

Resolve must identify:

- Required assumptions.
- Available evidence.
- Operational constraints.
- Estimated costs.
- Estimated timing.
- Residual risks.
- Missing information.
- Approval requirements.

Do not claim a supplier is available unless availability is supported by actual records.

## 39. AUDITOR — EVIDENCE VERIFICATION

Implement Auditor workflows for:

- Source verification.
- Timestamp verification.
- Data freshness verification.
- Calculation verification.
- Evidence completeness.
- Contradiction detection.
- Unsupported claim identification.
- Assumption verification.
- Investigation quality assessment.

Auditor must distinguish verified facts, model interpretations and unresolved uncertainty.

An AI-generated statement must not become a verified fact merely because another AI agent agrees with it.

Use deterministic validation and source retrieval where possible.

## 40. AGENT TOOL REGISTRY

Implement a controlled backend tool registry.

Each tool must include:

- Tool identifier.
- Tool description.
- Input schema.
- Output schema.
- Required permissions.
- Execution timeout.
- Data access scope.
- Side-effect classification.
- Audit requirements.
- Error handling.

Provide tools for:

- Intelligence search.
- Weather retrieval.
- Geographic analysis.
- Shipment retrieval.
- Supplier retrieval.
- Inventory retrieval.
- Consumption retrieval.
- Operational dependency analysis.
- Continuity calculation.
- Financial calculation.
- Scenario comparison.
- Document retrieval.
- Historical incident retrieval.
- Evidence retrieval.
- Report generation.

Agents must access operational data through authorised tools.

Do not provide unrestricted SQL execution, arbitrary shell execution or unrestricted access to credentials.

Treat external documents and intelligence feeds as untrusted content.

## 41. AI EXECUTION STATE

Implement explicit agent states:

- OFFLINE
- DISABLED
- IDLE
- QUEUED
- STARTING
- RETRIEVING_DATA
- ANALYSING
- EXECUTING_TOOL
- WAITING_FOR_DEPENDENCY
- WAITING_FOR_APPROVAL
- VERIFYING
- COMPLETED
- FAILED
- RETRYING
- CANCELLED

Persist meaningful transitions.

Expose authorised state changes through real-time events.

Do not represent idle agents as actively investigating.

## 42. NEURAL COMMAND INTERFACE

Create a dedicated AtlasIQ Neural Command workspace.

Use React Flow to visualise the actual AI workforce.

Display:

- Atlas Prime orchestration node.
- Specialised agent nodes.
- Actual task delegation connections.
- Parallel investigations.
- Sequential investigations.
- Tool invocation states.
- Active investigations.
- Waiting investigations.
- Completed investigations.
- Failed investigations.
- Human approval checkpoints.

Use Apache ECharts for:

- Agent execution throughput.
- Investigation completion trends.
- Average execution duration.
- Tool invocation frequency.
- AI token usage.
- AI cost trends.
- Agent failure rates.
- Queue depth.
- Investigation latency.

Use actual backend execution records.

Do not generate random charts.

## 43. INDIVIDUAL AGENT WORKSPACES

Each agent must have an inspectable workspace containing:

- Agent identity.
- Agent responsibilities.
- Current assignment.
- Current execution status.
- Available tools.
- Active investigation.
- Recent completed tasks.
- Recent failures.
- Retrieved evidence.
- Structured analytical outputs.
- Execution duration.
- Token usage.
- Estimated cost.
- Historical performance.
- Permission scope.

Display concise execution summaries and tool activity.

Do not claim to expose private model reasoning.

## 44. REQUIRED PREBUILT WORKFLOWS

AtlasIQ must not launch with an empty workflow builder.

Implement functional preconfigured workflow templates.

Every template must be editable, versioned, configurable and executable.

Each template must include:

- Workflow definition.
- Trigger.
- Node configuration.
- Data contracts.
- Error handling.
- Required integrations.
- Execution limits.
- Evidence requirements.
- Visual graph layout.
- Acceptance tests.

The following workflows are mandatory product targets. Implement them in prioritised phases rather than claiming incomplete workflows are operational.

## 45. WORKFLOW 01 — GLOBAL INTELLIGENCE INGESTION

Trigger: Scheduled monitoring.

Execution:

1. Retrieve configured intelligence feeds.
2. Validate provider responses.
3. Normalise records.
4. Deduplicate events.
5. Identify source provenance.
6. Classify event categories.
7. Geographically enrich records where possible.
8. Persist intelligence events.
9. Evaluate operational relevance.
10. Publish relevant intelligence events.
11. Update the Global Command Centre.

Outputs:

- New intelligence records.
- Source freshness information.
- Geographic event records.
- Ingestion metrics.
- Operational relevance indicators.

## 46. WORKFLOW 02 — SEVERE WEATHER MONITORING

Trigger: Scheduled weather monitoring or updated weather warning.

Execution:

1. Retrieve actual weather forecasts.
2. Retrieve official warnings where configured.
3. Validate source data.
4. Normalise forecast records.
5. Identify relevant hazard geometry.
6. Retrieve registered operational assets.
7. Calculate geographic exposure using PostGIS.
8. Identify affected transport corridors.
9. Identify affected mining operations.
10. Classify operational relevance.
11. Publish significant exposure events.
12. Update geographic weather layers.

Activate Sentinel when interpretation is required.

## 47. WORKFLOW 03 — TRANSPORT CORRIDOR DISRUPTION

Trigger: Road closure, infrastructure disruption or hazard exposure.

Execution:

1. Retrieve the disruption record.
2. Retrieve relevant corridor geometry.
3. Calculate geographic intersection.
4. Identify affected transport corridors.
5. Retrieve associated shipments.
6. Retrieve associated suppliers.
7. Identify affected operational sites.
8. Identify affected critical resources.
9. Evaluate disruption severity.
10. Activate Navigator where appropriate.
11. Create or update an incident.
12. Publish dashboard updates.

Outputs:

- Exposed corridors.
- Affected shipments.
- Affected suppliers.
- Operational dependencies.
- Supporting evidence.

## 48. WORKFLOW 04 — SHIPMENT DELAY INTELLIGENCE

Trigger: Shipment ETA update or detected transport disruption.

Execution:

1. Retrieve shipment records.
2. Compare previous and updated ETA.
3. Validate timing information.
4. Identify shipment contents.
5. Identify destination.
6. Identify operational dependencies.
7. Identify associated critical resources.
8. Calculate potential resource impact.
9. Trigger continuity recalculation.
10. Trigger financial recalculation where relevant.
11. Activate Navigator and Supply when investigation is justified.
12. Update shipment and incident records.

Do not invent revised delivery estimates when reliable information is unavailable.

## 49. WORKFLOW 05 — CRITICAL RESOURCE MONITORING

Trigger: Inventory update, consumption update or scheduled monitoring.

Execution:

1. Retrieve current inventory.
2. Retrieve consumption records.
3. Retrieve minimum reserve.
4. Retrieve replenishment schedules.
5. Validate units.
6. Validate data freshness.
7. Calculate projected inventory.
8. Calculate reserve breach time.
9. Calculate physical depletion time.
10. Identify potential interruption.
11. Evaluate configured thresholds.
12. Publish relevant resource events.
13. Update continuity charts.

Activate Supply when significant resource exposure requires investigation.

## 50. WORKFLOW 06 — MINE CONTINUITY FORECAST

Trigger: Significant resource, shipment or operational update.

Execution:

1. Retrieve affected mining operation.
2. Retrieve critical resource dependencies.
3. Retrieve current inventory.
4. Retrieve consumption assumptions.
5. Retrieve replenishment forecasts.
6. Calculate baseline continuity.
7. Calculate disruption scenario.
8. Calculate reserve breach.
9. Calculate physical depletion.
10. Calculate potential interruption duration.
11. Compare alternative replenishment scenarios.
12. Persist forecast records.
13. Publish updated continuity datasets.
14. Trigger financial exposure analysis where relevant.

Use deterministic backend calculations.

## 51. WORKFLOW 07 — FINANCIAL EXPOSURE ANALYSIS

Trigger: Operational interruption forecast or financial assumption update.

Execution:

1. Retrieve operational interruption forecast.
2. Retrieve approved financial assumptions.
3. Validate calculation units.
4. Calculate estimated interruption exposure.
5. Calculate additional operating costs where available.
6. Evaluate residual exposure.
7. Persist calculation results.
8. Evaluate configured thresholds.
9. Activate Quant for interpretation where appropriate.
10. Update financial charts.
11. Publish significant financial exposure events.

Do not present estimated exposure as realised loss.

## 52. WORKFLOW 08 — AUTONOMOUS AI INVESTIGATION

Trigger: Significant operationally relevant event.

Execution:

1. Retrieve triggering event.
2. Check for duplicate or existing investigations.
3. Retrieve relevant operational context.
4. Evaluate investigation eligibility.
5. Create investigation record.
6. Invoke Atlas Prime.
7. Select relevant specialised agents.
8. Execute approved tools.
9. Collect structured findings.
10. Identify missing information.
11. Execute required analytical calculations.
12. Invoke Auditor.
13. Consolidate verified findings.
14. Persist investigation results.
15. Create or update an incident.
16. Publish live execution events.
17. Generate an executive summary.

This workflow must use actual LangGraph orchestration.

## 53. WORKFLOW 09 — CONTINGENCY EVALUATION

Trigger: Significant operational incident or authorised user request.

Execution:

1. Retrieve incident context.
2. Retrieve affected resources.
3. Retrieve existing shipment and supplier records.
4. Retrieve approved response alternatives.
5. Evaluate timing assumptions.
6. Evaluate operational constraints.
7. Calculate baseline exposure.
8. Calculate alternative scenario costs.
9. Calculate residual exposure.
10. Invoke Resolve.
11. Invoke Quant where relevant.
12. Invoke Auditor.
13. Persist scenario comparisons.
14. Update financial comparison charts.
15. Request management review where required.

Do not automatically commit to suppliers or expenditure.

## 54. WORKFLOW 10 — GEOPOLITICAL SUPPLY CHAIN EXPOSURE

Trigger: Relevant geopolitical intelligence event.

Execution:

1. Retrieve geopolitical event.
2. Validate source information.
3. Identify affected geographic regions.
4. Retrieve customer supplier locations.
5. Retrieve transport corridors.
6. Retrieve relevant supply chain dependencies.
7. Determine operational relevance.
8. Activate Vanguard where justified.
9. Activate Navigator where justified.
10. Identify affected operations.
11. Generate evidence-backed findings.
12. Create an incident if thresholds are met.

## 55. WORKFLOW 11 — SUPPLIER DISRUPTION MONITORING

Trigger: Supplier update, shipment disruption or relevant external event.

Execution:

1. Retrieve supplier record.
2. Retrieve associated products and resources.
3. Retrieve dependent operations.
4. Retrieve outstanding shipments.
5. Identify alternative suppliers where recorded.
6. Evaluate supplier concentration.
7. Evaluate resource continuity implications.
8. Calculate potential exposure.
9. Activate Supply and Resolve where appropriate.
10. Update the operational dependency graph.
11. Create or update an incident.

## 56. WORKFLOW 12 — CASCADING DISRUPTION ANALYSIS

Trigger: Significant operational exposure.

Execution:

1. Identify the original disruption.
2. Retrieve directly affected entities.
3. Traverse upstream dependencies.
4. Traverse downstream dependencies.
5. Identify critical resources.
6. Identify dependent operational processes.
7. Identify potential secondary disruptions.
8. Calculate relevant continuity scenarios.
9. Calculate potential financial consequences.
10. Activate Oracle where appropriate.
11. Verify evidence.
12. Update the Operational Digital Twin.

Prevent uncontrolled dependency traversal.

Implement depth limits and cycle detection.

## 57. WORKFLOW 13 — INCIDENT CREATION AND ESCALATION

Trigger: Approved operational risk threshold exceeded.

Execution:

1. Retrieve triggering evidence.
2. Determine whether an incident already exists.
3. Create or update incident.
4. Assign severity according to documented rules.
5. Associate affected entities.
6. Associate investigation records.
7. Associate forecast records.
8. Associate financial exposure.
9. Identify responsible authorised users.
10. Generate internal notifications.
11. Request management review where required.
12. Update incident timelines.

Avoid duplicate incidents.

## 58. WORKFLOW 14 — INCIDENT REASSESSMENT

Trigger: Relevant new intelligence or operational update.

Execution:

1. Retrieve existing incident.
2. Retrieve updated intelligence.
3. Retrieve changed operational records.
4. Recalculate geographic exposure.
5. Recalculate continuity.
6. Recalculate financial exposure.
7. Compare previous and updated forecasts.
8. Determine whether material change occurred.
9. Reopen AI investigation where justified.
10. Update incident severity.
11. Update incident timeline.
12. Notify authorised users when appropriate.

## 59. WORKFLOW 15 — EXECUTIVE INTELLIGENCE BRIEFING

Trigger: Daily schedule or authorised request.

Execution:

1. Retrieve current operational conditions.
2. Retrieve significant incidents.
3. Retrieve upcoming disruption forecasts.
4. Retrieve critical resource exposure.
5. Retrieve financial exposure.
6. Retrieve completed investigations.
7. Retrieve outstanding decisions.
8. Aggregate analytical datasets.
9. Generate visual briefing components.
10. Generate concise evidence-backed executive summary.
11. Persist briefing.
12. Update Executive Intelligence workspace.
13. Generate optional PDF report.

The briefing must prioritise operationally relevant information.

Do not produce lengthy generic AI reports.

## 60. WORKFLOW 16 — DATA EXPORT AND REPORT GENERATION

Trigger: Authorised export request or approved reporting schedule.

Execution:

1. Validate export request.
2. Verify user permissions.
3. Retrieve requested datasets.
4. Apply active filters.
5. Apply date ranges.
6. Validate data classifications.
7. Include source provenance.
8. Generate requested file.
9. Verify file integrity.
10. Store generated artifact securely.
11. Persist export record.
12. Publish actual export completion event.
13. Provide authorised download access.

Support appropriate CSV, XLSX, JSON, GeoJSON, PDF and Parquet formats.

Use Celery for large exports.

## 61. WORKFLOW 17 — DATA SOURCE HEALTH MONITORING

Trigger: Scheduled health check.

Execution:

1. Retrieve configured provider registry.
2. Inspect last successful retrieval.
3. Inspect last attempted retrieval.
4. Inspect provider error history.
5. Evaluate freshness thresholds.
6. Identify unavailable providers.
7. Identify rate-limit failures.
8. Identify authentication failures.
9. Update provider health records.
10. Generate internal alerts where required.
11. Update System Health workspace.

Do not label stale data as live.

## 62. WORKFLOW 18 — AI INFRASTRUCTURE HEALTH MONITORING

Trigger: Scheduled monitoring.

Execution:

1. Inspect configured model provider.
2. Inspect recent AI execution failures.
3. Inspect recent model latency.
4. Inspect tool execution failures.
5. Inspect investigation backlog.
6. Inspect token usage.
7. Inspect configured cost limits.
8. Identify degraded services.
9. Update AI health records.
10. Update Neural Command.

Avoid unnecessary paid model calls for health monitoring.

## 63. WORKFLOW 19 — DATABASE AND BACKUP MONITORING

Trigger: Scheduled monitoring.

Execution:

1. Verify database connectivity.
2. Inspect database health.
3. Inspect storage availability.
4. Inspect backup status.
5. Identify failed backups.
6. Evaluate retention policies.
7. Record monitoring results.
8. Generate internal alerts where appropriate.

Perform actual backup restoration tests in isolated environments.

Do not claim backups are verified without restoration evidence.

## 64. WORKFLOW 20 — HISTORICAL INTELLIGENCE AND KNOWLEDGE INDEXING

Trigger: Completed investigation, resolved incident or approved document ingestion.

Execution:

1. Retrieve eligible records.
2. Validate data classification.
3. Verify organisation permissions.
4. Extract structured information.
5. Preserve source references.
6. Generate embeddings where appropriate.
7. Persist searchable records.
8. Update semantic retrieval indexes.
9. Record indexing status.
10. Make authorised knowledge available to future investigations.

Do not treat historical AI conclusions as automatically verified facts.

## 65. WORKFLOW DEPENDENCY ARCHITECTURE

The prebuilt workflows must communicate through persistent events and shared operational records.

Example:

Weather Monitoring
    → Transport Corridor Disruption
    → Shipment Delay Intelligence
    → Critical Resource Monitoring
    → Mine Continuity Forecast
    → Financial Exposure Analysis
    → Autonomous AI Investigation
    → Contingency Evaluation
    → Incident Escalation
    → Executive Briefing

Implement clear event ownership.

Prevent recursive trigger loops.

Implement correlation identifiers, event deduplication and workflow execution limits.

Do not allow every workflow update to trigger every other workflow indiscriminately.

## 66. REAL-TIME EVENT STREAMING

Implement SSE or WebSockets.

Stream authorised events including:

- workflow.started
- workflow.completed
- workflow.failed
- node.started
- node.completed
- node.failed
- node.retrying
- agent.started
- agent.tool_invoked
- agent.completed
- investigation.updated
- incident.updated
- forecast.updated
- financial.exposure_updated
- approval.requested
- export.progress_updated
- export.completed

Persist important events.

Support reconnection.

Support retrieval of missed events.

Use organisation-level access control.

Do not transmit another organisation's execution records.

## 67. WORKFLOW MONITORING DASHBOARD

Create a dedicated workflow operations dashboard.

Use Apache ECharts to display:

- Executions over time.
- Completed executions.
- Failed executions.
- Execution success rates.
- Average execution duration.
- Execution latency percentiles.
- Queue backlog.
- Scheduled workflow activity.
- Failure categories.
- Node execution frequency.
- Retry frequency.
- AI execution costs.
- Data ingestion throughput.

Allow filtering by:

- Workflow.
- Workflow version.
- Date range.
- Execution status.
- Agent.
- Operational site.
- Organisation where authorised.

Every chart must originate from actual execution records.

## 68. WORKFLOW EXECUTION HISTORY

Create an execution history workspace.

Display:

- Workflow name.
- Workflow version.
- Execution identifier.
- Trigger type.
- Start time.
- Completion time.
- Duration.
- Execution status.
- Number of completed nodes.
- Number of failed nodes.
- Retry count.
- AI usage.
- Generated artifacts.

Allow users to open a historical execution and inspect its actual graph.

Support historical execution playback without repeating external actions.

## 69. HUMAN APPROVAL INFRASTRUCTURE

Implement persistent approval checkpoints.

An approval request must contain:

- Approval identifier.
- Associated workflow execution.
- Associated investigation.
- Requested action.
- Supporting evidence.
- Relevant financial assumptions.
- Operational consequences.
- Required approval role.
- Expiration policy.
- Approval status.
- Decision timestamp.
- Authorised decision-maker.

Support:

- Approve.
- Reject.
- Request additional information.
- Expire.
- Cancel.

Persist all decisions.

Do not automatically approve consequential actions.

## 70. SECURITY AND ORGANISATION ISOLATION

Implement:

- Authentication.
- Role-based access control.
- Organisation isolation.
- Workflow ownership.
- Workflow editing permissions.
- Workflow execution permissions.
- Tool-level permissions.
- Approval permissions.
- Export permissions.
- Audit logging.
- Secure credential management.

Workflow execution must operate within an explicitly defined permission scope.

Prevent users from creating workflows that access unauthorised datasets.

Prevent agents from bypassing organisation-level restrictions.

## 71. WORKFLOW CREDENTIAL MANAGEMENT

Implement secure integration credential handling.

Support appropriate configuration for:

- Mapbox.
- Weather providers.
- News providers.
- Infrastructure providers.
- Maritime providers.
- Aviation providers.
- AI model providers.
- Customer integrations.
- Approved notification services.

Store secret values securely.

Reference credentials through identifiers rather than embedding secret values in workflow definitions.

Do not expose secret values in frontend responses, workflow exports, logs or AI traces.

Public browser map tokens must be appropriately restricted.

## 72. AI COST MANAGEMENT

Implement configurable AI execution limits.

Support:

- Maximum model calls per investigation.
- Maximum tokens per investigation.
- Maximum investigation duration.
- Maximum agent execution depth.
- Maximum parallel investigations.
- Daily AI spending limits.
- Organisation-level spending limits.
- Investigation cooldown periods.
- Duplicate investigation suppression.
- Configurable model selection.

Use deterministic monitoring for routine checks.

Only activate AI when analytical interpretation is justified.

Do not continuously invoke models to create the appearance of activity.

## 73. FAILURE HANDLING

Implement failure handling for:

- External provider unavailability.
- Invalid provider responses.
- Rate limits.
- Authentication failures.
- Database unavailability.
- Redis unavailability.
- Worker interruption.
- Scheduler interruption.
- Model provider failure.
- Model timeout.
- Tool failure.
- Invalid model output.
- Invalid workflow configuration.
- Missing operational records.
- Failed calculations.
- Export generation failure.

Classify errors as retryable or non-retryable.

Apply bounded retries.

Persist failure details.

Expose meaningful failure states in the interface.

Do not silently mark failed nodes as completed.

## 74. WORKFLOW RECOVERY

Implement recovery after worker or application restart.

The recovery coordinator must:

1. Identify interrupted executions.
2. Inspect persistent node execution state.
3. Identify expired execution leases where applicable.
4. Determine whether tasks can safely resume.
5. Requeue eligible tasks.
6. Avoid repeating completed side effects.
7. Preserve completed node results.
8. Record recovery events.
9. Restore appropriate execution state.

Use persistent checkpoints for AI investigations.

Do not restart entire workflows unnecessarily.

## 75. OBSERVABILITY

Integrate Prometheus, Grafana and Langfuse where justified.

Monitor:

- Workflow execution duration.
- Node execution duration.
- Worker availability.
- Queue depth.
- Task failure rates.
- Scheduler health.
- External provider health.
- Database latency.
- AI execution latency.
- AI token usage.
- AI execution costs.
- Tool invocation frequency.
- Investigation throughput.

Expose relevant operational metrics within AtlasIQ.

Redact sensitive data.

## 76. BACKEND API REQUIREMENTS

Implement documented endpoints for:

- Workflow listing.
- Workflow creation.
- Workflow retrieval.
- Workflow editing.
- Workflow validation.
- Workflow publication.
- Workflow activation.
- Workflow deactivation.
- Workflow execution.
- Workflow cancellation.
- Workflow retry.
- Workflow execution history.
- Workflow execution details.
- Node execution details.
- Node registry retrieval.
- Workflow template retrieval.
- Schedule configuration.
- Approval requests.
- Approval decisions.
- Agent execution history.
- Investigation retrieval.
- Workflow metrics.
- Workflow event streaming.
- Artifact retrieval.

Use FastAPI and typed schemas.

Generate OpenAPI documentation.

Implement appropriate pagination, filtering and authorisation.

## 77. FRONTEND DATA COMMUNICATION

Use TanStack Query for server-state management.

Use Zustand for appropriate client-side workspace state.

Use React Flow for visual workflow definitions and execution graphs.

Use Apache ECharts for analytical metrics.

Use Dockview for configurable workspace layouts.

Use actual backend APIs for all authoritative workflow data.

Do not persist authoritative workflow execution state solely in browser local storage.

## 78. MAP AND WORKFLOW INTEGRATION

Connect workflow executions to the AtlasIQ geographic intelligence engine.

When a workflow concerns geographic entities:

- Associate relevant geographic identifiers.
- Highlight affected regions.
- Highlight affected transport corridors.
- Highlight affected shipments.
- Highlight affected mining operations.
- Display associated incident severity.
- Provide access to supporting intelligence.

Selecting a map event must allow authorised users to inspect its associated workflow and investigation.

Selecting a workflow execution must allow users to navigate to relevant geographic entities.

## 79. OPERATIONAL DIGITAL TWIN INTEGRATION

Connect workflows to actual operational dependency records.

When a disruption affects an operational entity:

- Update relevant exposure records.
- Highlight affected dependency relationships.
- Identify upstream dependencies.
- Identify downstream dependencies.
- Display cascading exposure.
- Associate relevant investigations.
- Associate relevant forecasts.
- Associate relevant incidents.

Do not modify permanent operational relationships merely because a temporary disruption occurred.

Represent temporary exposure separately.

## 80. CONTINUITY AND FINANCIAL VISUALISATION

When a workflow recalculates resource continuity or financial exposure, publish structured analytical datasets.

Update relevant ECharts visualisations:

- Inventory depletion curves.
- Reserve threshold markers.
- Expected replenishment markers.
- Potential interruption windows.
- Financial exposure charts.
- Contingency comparison charts.
- Scenario sensitivity charts.

The frontend must display the calculation timestamp and assumptions.

Do not calculate authoritative operational exposure independently in unrelated frontend components.

## 81. WORKFLOW TESTING ENVIRONMENT

Create an isolated workflow testing environment.

Support:

- Synthetic operational records.
- Mock external provider responses.
- Controlled event injection.
- Individual node testing.
- Workflow validation.
- Full workflow execution testing.
- Historical event replay.
- Failure simulation.
- Approval testing.

Clearly label all synthetic executions.

Prevent test workflows from executing production external actions.

## 82. MANDATORY AUTOMATED TESTS

Implement tests for:

- Workflow definition validation.
- Invalid node types.
- Invalid connections.
- Data mapping validation.
- Workflow versioning.
- Trigger execution.
- Scheduled execution.
- Event-driven execution.
- Sequential execution.
- Parallel execution.
- Conditional branching.
- Join behaviour.
- Retry behaviour.
- Timeout behaviour.
- Cancellation.
- Human approval.
- Worker interruption recovery.
- Duplicate event handling.
- Duplicate task handling.
- Organisation isolation.
- Tool permission enforcement.
- Real-time event delivery.
- Export generation.
- Database persistence.
- AI output validation.
- Operational calculation accuracy.

Do not weaken tests to achieve passing results.

## 83. MANDATORY MINING DEMONSTRATION SCENARIO

Create a clearly labelled fictional mining operation.

Use the following synthetic operational assumptions:

- Fuel inventory: 96,000 litres.
- Hourly fuel consumption: 2,500 litres.
- Minimum reserve: 10,000 litres.
- Delayed replenishment ETA: 48 hours.
- Estimated financial exposure per interruption hour: A$25,000.
- Hypothetical alternative supplier incremental cost: A$35,000.

Expected deterministic calculations:

- Time until reserve breach: 34.4 hours.
- Time until physical depletion: 38.4 hours.
- Potential interruption duration: 9.6 hours.
- Estimated financial exposure: A$240,000.
- Illustrative net cost avoidance: A$205,000 if the alternative completely prevents interruption.

These calculations assume constant consumption, sufficient replenishment, immediate operational recovery and no additional residual costs.

Do not present this fictional scenario as an actual mining customer.

## 84. END-TO-END DEMONSTRATION WORKFLOW

Execute the following scenario:

1. A scheduled monitoring workflow retrieves weather intelligence.
2. The ingestion service validates the source response.
3. The intelligence record is persisted.
4. A relevant hazard is identified.
5. PostGIS calculates geographic exposure.
6. An affected transport corridor is identified.
7. An associated fuel shipment is identified.
8. A delayed delivery scenario is recorded.
9. The operational dependency engine identifies the fictional mine.
10. The resource workflow retrieves stored inventory.
11. The continuity engine calculates reserve breach.
12. The continuity engine calculates physical depletion.
13. The financial engine calculates estimated exposure.
14. Atlas Prime initiates an investigation.
15. Sentinel interprets environmental intelligence.
16. Navigator investigates transport exposure.
17. Supply analyses resource implications.
18. Quant interprets financial exposure.
19. Resolve evaluates hypothetical alternatives.
20. Auditor verifies evidence and assumptions.
21. An incident is created.
22. The geographic map highlights affected entities.
23. The operational dependency graph highlights the disruption chain.
24. The continuity chart updates.
25. The financial chart updates.
26. The workflow graph displays actual execution.
27. Neural Command displays actual agent activity.
28. The incident timeline records execution events.
29. A management approval request is created.
30. An executive briefing is generated.
31. A PDF investigation report is generated.
32. An Excel analytical dataset is generated.
33. All execution records remain available after restart.

If actual weather conditions do not create the intended disruption, use a clearly labelled synthetic hazard event to demonstrate downstream behaviour.

Do not fabricate a live weather warning.

## 85. INDEPENDENT BACKEND OPERATION TEST

Verify that the hosted or locally running backend operates without the frontend.

Test:

1. Start backend services.
2. Activate a scheduled monitoring workflow.
3. Close the browser.
4. Allow the schedule to execute.
5. Inspect worker logs.
6. Inspect persistent execution records.
7. Verify actual task completion.
8. Reopen the application.
9. Verify execution history is displayed.
10. Verify relevant dashboard updates are available.

For true independence from the user's personal computer, deploy to an authorised hosted environment and verify execution there.

Do not claim cloud independence when the backend is still running only on the user's laptop.

## 86. DEPLOYMENT ARCHITECTURE

Prepare Docker services for:

- Frontend.
- FastAPI backend.
- Celery workers.
- Celery Beat scheduler.
- PostgreSQL with required extensions.
- Redis.
- Monitoring infrastructure.
- Reverse proxy.
- Secure artifact storage where required.

Use persistent volumes.

Implement restart policies.

Implement health checks.

Configure secure service networking.

Do not expose PostgreSQL or Redis publicly without a justified secure architecture.

Do not purchase hosting or change production DNS without authorisation.

## 87. IMPLEMENTATION PRIORITIES

### Phase 1 — Workflow foundation

Implement:

- Persistent workflow definitions.
- Workflow versions.
- Node registry.
- Execution state machine.
- Celery execution integration.
- Scheduler integration.
- Event publication.
- Basic React Flow editor.

### Phase 2 — Operational workflows

Implement:

- Weather ingestion.
- Geographic exposure.
- Shipment exposure.
- Critical resource monitoring.
- Mine continuity.
- Financial exposure.

### Phase 3 — AI orchestration

Implement:

- Atlas Prime.
- Relevant specialised agents.
- Tool registry.
- Persistent investigation state.
- Evidence verification.
- Neural Command visualisation.

### Phase 4 — Operational response

Implement:

- Incident creation.
- Contingency comparison.
- Human approval.
- Executive briefings.
- Data exports.

### Phase 5 — Reliability and expansion

Implement:

- Recovery testing.
- Security testing.
- Monitoring.
- Additional workflow templates.
- Historical replay.
- Performance optimisation.
- Deployment verification.

Do not attempt to build every advanced workflow before establishing a reliable execution foundation.

## 88. REQUIRED IMPLEMENTATION DELIVERABLES

Produce:

- Actual workflow engine source code.
- Actual workflow database migrations.
- Actual workflow node registry.
- Actual trigger engine.
- Actual Celery worker configuration.
- Actual scheduler configuration.
- Actual LangGraph orchestration.
- Actual React Flow workflow editor.
- Actual Neural Command workspace.
- Actual execution event infrastructure.
- Actual workflow monitoring dashboards.
- Actual workflow templates.
- Actual automated tests.
- Actual Docker configuration.
- API documentation.
- Architecture documentation.
- Workflow implementation inventory.
- Workflow verification report.

Create the following documentation:

- ATLASIQ_WORKFLOW_ARCHITECTURE.md
- ATLASIQ_WORKFLOW_NODE_REGISTRY.md
- ATLASIQ_WORKFLOW_TEMPLATE_LIBRARY.md
- ATLASIQ_AI_ORCHESTRATION_ARCHITECTURE.md
- ATLASIQ_WORKFLOW_EXECUTION_API.md
- ATLASIQ_WORKFLOW_DEPLOYMENT_GUIDE.md
- ATLASIQ_WORKFLOW_TEST_REPORT.md
- ATLASIQ_WORKFLOW_IMPLEMENTATION_STATUS.md

## 89. ACCEPTANCE CRITERIA

Do not classify the implementation as complete unless:

- Workflows are persistently stored.
- Workflow versions are supported.
- Scheduled triggers execute.
- Event triggers execute.
- Manual triggers execute.
- Actual backend workers execute workflow nodes.
- Conditional branches work.
- Parallel execution works.
- Execution states are persistent.
- Workflow graphs display actual execution.
- Agent graphs display actual execution.
- AI agents retrieve authorised operational records.
- Deterministic calculations are verified.
- Operational workflows communicate with one another.
- Maps update from actual backend records.
- Charts update from actual backend datasets.
- Incidents persist.
- Approval checkpoints work.
- Data exports contain actual records.
- Failures are visible.
- Interrupted executions can recover safely.
- Organisation isolation is enforced.
- Monitoring continues without the frontend.
- Synthetic information is clearly labelled.
- The end-to-end demonstration has been executed and verified.

## 90. FINAL ENGINEERING DIRECTIVE

Do not provide another conceptual architecture without implementation.

Do not create a decorative workflow builder.

Do not create fake AI agents.

Do not create fake execution streams.

Do not create disconnected dashboards.

Do not fabricate live intelligence.

Do not fabricate operational records.

Do not install software without integrating it.

Audit the existing AtlasIQ repository.

Implement the persistent workflow execution engine.

Implement the scheduled and event-driven trigger infrastructure.

Implement the background worker architecture.

Implement the visual workflow editor.

Implement the preconfigured operational workflows.

Implement the AI investigation orchestration.

Implement the actual agent execution visualisation.

Connect workflows to the geographic intelligence engine.

Connect workflows to the operational database.

Connect workflows to the Operational Digital Twin.

Connect workflows to the Mine Continuity Engine.

Connect workflows to the Financial Exposure Engine.

Connect workflows to the Incident Management Engine.

Connect workflows to the Data Export Engine.

Connect workflow execution events to the dashboard.

Implement human supervision, permissions, evidence verification, cost controls and failure recovery.

Execute automated tests.

Execute the complete end-to-end demonstration.

Produce evidence of actual functionality.

Document every remaining blocker.

The objective is to transform AtlasIQ into an always-on, visually observable, interconnected operational intelligence system that continuously monitors the world, understands operational dependencies, anticipates disruptions and supports evidence-backed management decisions.

Proceed with actual engineering implementation.