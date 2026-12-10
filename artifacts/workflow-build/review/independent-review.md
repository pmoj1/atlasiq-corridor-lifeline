# Independent workflow foundation review

Scope: source/read-only review of engine, node/template registry, API/gateway; product ownership separately includes workflow_worker.py and deployment/docs only. No engine/API product edits, browser actions, model calls or main-service changes.

Final source verdict: no remaining demonstrated blocker for the narrow deterministic saved-assessment→planning approval→JSON demo after the publication race/cursor fixes. Full directive remains partial.

- Closed Pydantic models, node allowlist, cycle/duplicate/reference checks and literal demo scope reject unsupported code/tool/organization definitions.
- Definition snapshots and version-scoped input/idempotency keys preserve immutable historical execution identity. Explicit historical version selection is required; publication retires previous automatic trigger eligibility.
- Actual initial race evidence showed snapshot read→publication→enqueue could schedule retired v1. Owner fixed latest/active/due checks inside enqueue transaction; independent identical event+interval repros now return no execution (after-fix JSON). This is a real correctness fix, not just a query label.
- Owner/lease fencing prevents a second active claim; expired claims replay only deterministic handlers. Artifact/approval changes share SQLite transactions with execution/event state. No consequential external handler exists.
- Approvals pause real work, persist evidence and human decision, reject contradictory repeat decisions, and retain no-external-action output. Human identities remain self-reported and enterprise authorization remains missing.
- Separate actual CLI processes persisted scheduled work/approval continuation and correctly calculated34.4h reserve,38.4h physical,AUD240000. Source/model data stayed synthetic/injected; both parent and subprocess sockets forbidden.
- Genuine SSE emits durable actual workflow events and reconnect replay;17 engine/HTTP tests passed. Cursor overflow finding sent lead and bounded validation added; no WebSocket/Redis or customer subscription isolation claim.
- Independent worker does not load keys or unrelated investigation managers;4 harness tests passed. Candidate Docker/Compose remain unbuilt/unhosted. Local execution stops if the host sleeps/off.

No full-suite count invented. Root handover documents describe missing target software/templates/services explicitly. Original failed race evidence and final passing evidence remain separate files.
