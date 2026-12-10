# AtlasIQ AI orchestration architecture

10 December 2026. The new deterministic Workflow Engine and the existing bounded model integration are distinct components. **No LangGraph implementation or nine-agent autonomous execution is claimed by this increment.**

The existing automatic live-feed integration executes Sentinel then Auditor through a configurable OpenAI Responses REST adapter. It records actual receipt IDs/model/token usage when returned. Manual investigations expose two fixed read-only tools for saved continuity/context. New workflow definitions do not gain model/network access merely by using agent-like names; unsupported AI node types are rejected. The independent workflow CLI does not load private credentials, launch live agents or make paid calls.

Atlas Prime currently describes deterministic coordination; Supply/Quant/Resolve calculations are deterministic domain capabilities, not proof of separate named model agents. Vanguard, Navigator and Oracle do not have completed agent services. Existing source interpretations and historical provider receipts remain available in their original workspaces. Details and limits: [AI verification](ATLASIQ_AI_VERIFICATION.md).

```mermaid
flowchart LR
  WF[Persisted deterministic workflow] --> CALC[Saved assessment and Python calculators]
  WF --> APPROVAL[Human review checkpoint]
  WF --> JSON[Local JSON artifact]
  FEED[Cached real feed snapshot] --> SENTINEL[Existing bounded Sentinel]
  SENTINEL --> AUDITOR[Existing bounded Auditor]
  AUDITOR --> RECEIPTS[Recorded findings and provider receipts]
```

There is no asserted edge from a real feed to verified mine impact, or from a workflow node to supplier action. Synthetic mine assumptions retain their provenance. Lexical claim screening and source-ID membership are partial safeguards, not semantic truth verification. All operational authority flags remain not_established; human review is mandatory.

Target migration requires persistent LangGraph investigation checkpoints, permission-scoped retrieval tools, bounded calls/tokens/runtime/monetary budgets, evidence schemas and an explicit workflow→investigation correlation. Keep Celery task delivery separate from LangGraph reasoning and business workflow state. Add those services only with actual execution/recovery tests, not dependency-only status. Existing attempt caps, indeterminate-call no-replay protection and receipt retention must survive that migration. No fresh paid provider verification was performed for this workflow build.
