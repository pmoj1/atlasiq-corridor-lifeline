# AtlasIQ workflow node registry

10 December 2026. Source of truth: `corridor_lifeline/workflow_nodes.py`; frontend palettes must retrieve the backend registry rather than invent executors. This increment implements a closed deterministic demonstration registry. It does not implement the full target library in the workflow directive.

| Type | Handler / output | Side effects |
|---|---|---|
| data.assessment_lookup | Load exact saved assessment using execution assessment_id | Read-only |
| analytics.resource_continuity | Existing deterministic inventory/reserve/depletion/exposure calculator | Read-only |
| analytics.scenario_comparison | Existing deterministic comparison using saved assumptions/options | Read-only |
| control.condition | Bounded dotted field lookup and eq/gt/gte/lt/lte comparison | Read-only |
| control.join | Wait for upstream dependencies; sequential execution, not parallel workers | Read-only |
| control.human_approval | Persistent explicit human checkpoint | Local approval only |
| output.json_artifact | Persist input/output/provenance JSON | Local artifact only |

Configuration models are strict Pydantic objects with extra fields forbidden. Registry records expose version, configuration schema, declared input/output objects, side-effect class, demo permission scope, timeout/retry description and `no_model_calls`. No user code, import path, shell, arbitrary SQL or arbitrary URL handler can be registered through definitions. Dotted lookups are depth bounded; comparison types are checked. A registry timeout label does not by itself prove hard preemption; actual engine behavior and verification are in the architecture/test reports.

Permissions currently mean the single trusted demonstration scope, not production identity or organization membership. Numeric analytics remain authoritative Python backend calls; a workflow label does not create a separate AI analyst. Unknown/missing fields fail instead of being substituted with zero.

Not implemented in this registry: provider retrieval, unit conversion, PostGIS exposure, external webhooks, general data transformations, customer documents/ERP, AI/LangGraph nodes, network notifications, supplier orders, PDF/XLSX/Parquet/GeoJSON generators, arbitrary loops, waits/event joins, or a general plugin extension system. These must stay unavailable rather than appear as executable palette choices.
