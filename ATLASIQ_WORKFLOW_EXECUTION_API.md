# AtlasIQ workflow execution API

10 December 2026. The existing authenticated compatibility gateway mounts typed FastAPI workflow routes on the same service/database. Do not expose the direct ASGI app as an unprotected second server. Mutation requests retain the existing same-origin CSRF/session requirements. Current organization scope is explicitly `demo`; rejecting a non-demo field is not enterprise membership authorization.

| Method and path | Actual operation |
|---|---|
| GET /api/v1/workflows/registry | Backend-approved executable node metadata/config schemas |
| GET /api/v1/workflows/templates | Actual implemented templates |
| GET /api/v1/workflows/definitions | Stored definition/version records, bounded list |
| POST /api/v1/workflows/definitions | Validate/create next immutable draft version |
| POST /api/v1/workflows/definitions/{id}/publish | Publish latest draft; retire prior schedule eligibility |
| POST /api/v1/workflows/definitions/{id}/execute | Queue a published version; return persistent execution |
| GET /api/v1/workflows/executions | Bounded recent execution list |
| GET /api/v1/workflows/executions/{id} | Actual definition snapshot, node states, events, artifacts and approvals |
| GET /api/v1/workflows/executions/{id}/events?after=N | Persisted ordered event history after durable cursor |
| POST /api/v1/workflows/executions/{id}/approve | Record explicit planning decision at a pending checkpoint |
| POST /api/v1/workflows/executions/{id}/cancel | Persist cancellation and prevent later result commit |
| GET /api/v1/workflows/executions/{id}/stream?after=N | Gateway SSE with durable IDs/replay; actual HTTP tests, not WebSockets |

Execution input is a strict object with `inputs.assessment_id`, optional `idempotency_key` and optional published `version`. No arbitrary dataset, code, URL or model tool arguments are accepted. Same workflow/version/key plus same inputs returns the original execution; conflicting inputs fail. If version is omitted the latest published version is chosen; historical selection must explicitly pass version. Execution snapshots retain their original definition even when a new draft is published.

Approval input contains decision, reviewer and reason. It records a local human planning decision; the service does not execute external actions. Reviewer attribution remains self-reported until real identity/RBAC exists. Decision records are immutable; conflicting repeat decisions fail, and cancel/reject cannot silently become approval. Full expiration, role membership, delegation and external action approval infrastructure remain missing.

The engine supports manual, named-event and fixed-interval trigger primitives. Schedule minimum60seconds; this is not cron, local-time monitoring windows, monthly calendars or a promise of external collection. Updating activation/schedule currently uses a new immutable definition publication. Backend event triggering exists; a fully authenticated signature-verified external webhook/event ingestion bus is not implied. Publish/activation race acceptance is documented in the test report.

SSE uses the gateway session/Host protections, checks session validity while connected, provides a heartbeat and Last-Event-ID/query replay, caps a connection at25seconds and rate-limits new stream connections. The browser must reconnect/refetch using durable cursor IDs. It streams recorded workflow events, not invented agent activity, full model reasoning or enterprise cross-tenant subscriptions. No Redis/WebSocket implementation is claimed. Invalid/bounded cursors and actual HTTP stream checks are acceptance requirements; see the test report.

Definition schemas reject unknown nodes, cycles, duplicate IDs/edges, invalid references/configurations and unsupported organizations. Published compatibility remains deliberately narrow. API validation/state errors are sanitized; successful request acceptance is not equivalent to workflow completion. Inspect persisted status/events. Generic editing, standalone validation/diff/restore endpoints, comprehensive cursor pagination/filtering, node retry APIs, webhook APIs, artifact-download formats and workflow metrics are not all supplied by this increment.

Source: `api_v1.py`, `mining_server.py` gateway stream, `workflow_engine.py`, `workflow_nodes.py`. [Test report](ATLASIQ_WORKFLOW_TEST_REPORT.md) separates executed source/HTTP/worker checks from missing acceptance.
