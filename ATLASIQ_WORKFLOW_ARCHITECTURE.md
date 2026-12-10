# AtlasIQ workflow architecture

10 December 2026. This increment adds a deterministic, persisted demonstration workflow foundation alongside existing global intelligence and mining services. It does not replace them and does not establish the complete autonomous-platform directive.

```mermaid
flowchart LR
  UI[Shared workflow workspace] --> API[Authenticated typed API gateway]
  API --> ENGINE[Workflow Engine]
  CLI[Independent workflow CLI scheduler] --> ENGINE
  ENGINE --> DB[(SQLite demonstration ledger)]
  ENGINE --> NODES[Closed deterministic node registry]
  NODES --> SAVED[Saved assessment snapshot]
  NODES --> CALC[Continuity and contingency calculators]
  NODES --> REVIEW[Persistent human checkpoint]
  NODES --> ARTIFACT[Local JSON artifact]
  DB --> API
```

Definitions/versions describe intended work; execution/node/event/approval/artifact records describe actual work. Historical execution state must stay bound to its published definition snapshot. Only registry-approved deterministic handlers execute; arbitrary code, tools, SQL, URLs and undeclared node types are not a workflow extension mechanism.

The independent CLI uses WorkflowEngine(service,start_worker=False), with a narrow service.store context. It invokes run_due() and run_pending() without a frontend or an unrelated investigation-worker constructor. A filesystem lock restricts duplicate CLI scheduler ownership; engine transactional leases coordinate claimed deterministic work. Real heartbeat files describe completed loop checks, not fabricated node progress. API consumers must use persisted node events/status rather than timed animations.

The scope is one trusted demonstration organization, not authenticated enterprise membership. Human approval is a recorded planning decision; no supplier order, routing command, production change or external notification can execute. Conditions use restricted field references/operators; a join represents dependencies and does not by itself imply parallel compute. Local JSON output is an artifact, not a PDF/Excel/cloud-storage implementation.

The approved target remains PostgreSQL durable business state, Redis/Celery task delivery, one Beat scheduler, LangGraph bounded model reasoning, permission-scoped typed APIs and SSE/WebSocket event delivery/replay. Current compatibility choices are explicit temporary implementations. Package/configuration presence alone is not functional equivalence. See [implementation status](ATLASIQ_WORKFLOW_IMPLEMENTATION_STATUS.md), [node registry](ATLASIQ_WORKFLOW_NODE_REGISTRY.md), [execution API](ATLASIQ_WORKFLOW_EXECUTION_API.md), [AI architecture](ATLASIQ_AI_ORCHESTRATION_ARCHITECTURE.md) and [deployment guide](ATLASIQ_WORKFLOW_DEPLOYMENT_GUIDE.md).

Actual schema/state-machine/lease and causal-integration acceptance is subject to the independent implementation review and test evidence; no full33-step severe-weather demonstration or Mac-off hosting claim is made by this diagram.
