# AtlasIQ security audit — 10 December 2026

**Verdict: protected single-workspace development prototype; not approved for customer data or production.** Baseline `f77946e`; initial evidence sealed at `fd20f59`; bounded repair branch `codex/backend-remediation-20261210`. Initial artifacts remain unchanged. No production infrastructure changes, auditor reading of real credential values, paid provider requests or broad security clearance occurred.

## Verified boundary and scope

Fresh initial suite182/182 passed with provider credentials removed and external sockets blocked. Additional isolated loopback HTTP/direct-ASGI probes12/12 passed: unauthenticated typed reads, forged Host, cross-origin POST, missing CSRF, session expiry, Secure/HttpOnly/SameSiteStrict cookie settings, nonfinite/oversized JSON, static-path traversal rejection and direct-ASGI forged-header denial. [Probe evidence](artifacts/backend-audit/security-ai/api-probes.json) uses a separate temporary SQLite/service, not the running main application. Cookie attributes were inspected; real TLS termination was not tested.

The gateway checks Host, exact Origin, session and CSRF for mutations. Login secret comparison is constant-time; sessions expire after eight hours and are memory-only. The direct typed ASGI layer requires the gateway's internal state proof; HTTP headers alone cannot grant it. Public shell assets include only the CSRF nonce, not the login or provider secret. Fixed asset allowlists and CSP restrict scripts/workers/connect destinations. SQL queries use parameters and dynamic record text is generally rendered with textContent. Static live-agent innerHTML is constant markup. No demonstrated SQL injection, XSS, credential exposure or unauthorized operational dispatch was established. This is bounded review/probe evidence, not an exhaustive penetration test.

The local legacy health check uses a fixed loopback destination, disabled proxies, rejected redirects, response-size/service/version gates, and no cloud-origin probe. Reviewed mining tools do not accept arbitrary outbound URLs, arbitrary SQL/shell execution or privileged writes. Upload/document ingestion is absent, so upload MIME/malware/tenant controls are missing rather than verified. External providers still require an outbound policy and commercial licensing review before production.

## P1 customer/pilot release gate: identity and tenant authorization

There is one shared demonstration login secret, not an OIDC/OAuth user system. No organizations/memberships/RBAC or principal-level object authorization exist. Domain records use a constant fictional tenant; assessments and approvals do not carry a real authenticated organization ownership boundary. Reviewer/actor names are self-reported. Testing two shared-secret sessions would not demonstrate two-organization isolation.

Before customer use, implement server-authenticated identity/membership, role enforcement, tenant ownership on all records/joins/jobs/retrieval/reports/streams, and independently attributable approval actors. Verify A→B read/write/join/worker denial with genuine isolated test organizations. Preserve synthetic single-workspace scope until then. No existing customer breach was proven; absence of the required isolation is itself an unresolved release blocker. Logout/revocation, complete access/configuration audits and secure retention/deletion processes also remain missing.

## Credential handling

Provider credentials stay outside Git in server environment or an explicitly configured local owner-only file. The local helper validates input, uses atomic private-file writes, checks ownership/permissions/symlinks on load, does not return keys publicly and loads saved credentials only at startup/explicit setup. Local file storage is not encrypted. Cloud configuration must use environment secrets; the credential-writing endpoint is loopback-only and disabled for a configured public origin. No real credential file was inspected. Enterprise rotation, secret-manager integration and key-access audit remain unimplemented.

## Sanitized secret scan

No Gitleaks, TruffleHog, pip-audit, Bandit, OSV scanner, Safety or Trivy executable was available on PATH; none was installed. A bounded custom pattern scan inspected465 tracked working files and1123 reachable Git-history blobs,99,999,003 history bytes.84 blobs were excluded by per-blob3MB/aggregate100MB limits. Only two deliberate credential-format fixtures in tests/test_mining_credentials.py and their same historical blob matched the selected patterns. No actual exposed credential was established. Matched values were never printed or stored in reports.

This does **not** establish absence of secrets. Entropy formats, untracked/ignored/runtime files, excluded blobs, images and container layers were not comprehensively scanned. See [sanitized results and exclusions](artifacts/backend-audit/security-ai/security-scan-results.json). A maintained full scanner and CI prevention gate remain required before publication/pilot.

## Dependency vulnerability lookup

Twenty installed project-venv Python distributions were checked by exact package/version against the current [official OSV batch API](https://google.github.io/osv.dev/post-v1-querybatch/). Result:0 advisory entries, no pending pagination. [Exact packages and response](artifacts/backend-audit/security-ai/dependency-security.json). This was a public advisory lookup sending only package identifiers/versions; no upgrade occurred. Advisory coverage does not prove packages safe or determine exploitability. OS/container images, self-hosted vendor JavaScript, unsupported ecosystems and unpublished vulnerabilities remain outside this result. No container/image scanner execution is claimed.

## Worker and AI repairs

The initial audit established two P1 defects: run-write failure killed an enabled worker, and manual AI output discarded received provider IDs/token usage. Repairs now contain persistence failure, expose liveness/degraded state, retain pending results without replaying their model operations, durably mark attempted provider boundaries, block identical indeterminate content after restart and retain sanitized manual receipts on completion/partial failure. Six new worker and six receipt tests plus affected integration/security tests pass51/51. See [repair evidence](artifacts/backend-audit/remediation/security-ai/affected-test-results.json), [initial reproduction after repair](artifacts/backend-audit/remediation/security-ai/initial-repro-after-repair.json) and [AI verification](ATLASIQ_AI_VERIFICATION.md).

These repairs do not create enterprise authorization, a monetary spend cap, durable distributed scheduling or complete semantic verification. Model tools remain read-only; human review is mandatory, and operational authority remains not_established. No paid provider call was made during repair validation.

## Infrastructure and audit limitations

The current HTTP host relies on a separate configured HTTPS reverse proxy for external access. Nonloopback CLI startup requires a sufficiently long token and HTTPS public origin, but no cloud proxy/TLS/firewall/container deployment was verified here. Sessions are not a centralized revocable identity service. SQLite/local snapshots/backups are not automatically encrypted. Request logging intentionally suppresses sensitive bodies/URLs; this avoids routine key leakage but is not a full structured access/security audit system. Incident/job events exist; end-to-end correlation, externally observed worker heartbeat, incident response, off-host encrypted backups and complete recovery guarantees remain incomplete.

No P0 exploit or real data corruption was established in this scope. Full causal backend workflow, real-time stream isolation, independently durable workers and customer/pilot security remain unresolved. The lead's [final integrated test report](artifacts/backend-audit/remediation/tests/test-results.json) records the final suite count; this specialist does not invent that count. Deployment/publication requires separate verified gates, not a passing local test total.

## Integrated lead verification and runtime handover

The final integrated backend suite passed **215/215**, with zero failures/errors/skips; all **11 Node behavior checks** also passed. Syntax, actual generated OpenAPI drift and offline corridor examples passed. These counts are separate from specialist focused probes. [Exact final results/source hashes](artifacts/backend-audit/remediation/tests/test-results.json).

The lead replayed an actual isolated API/job/incident/planning-decision/export subset and checked all eight current views at 1440×900, including reload and downloaded briefing. This does not complete the missing source-event/spatial chain. After a private local backup, main port 8780 was restarted with the existing data and explicit weather monitoring; readiness/core compatibility and database integrity are OK. Automatic AI remains disabled with cap 1 / used 1 and the historical run preserved. The app normally loads its configured key; auditors did not read or display secret values. QA services were stopped. [Runtime evidence](artifacts/backend-audit/remediation/main-runtime-final.json). Full classification remains **LEVEL 1 — BASIC PROTOTYPE**, as defined in [the compliance report](ATLASIQ_BACKEND_COMPLIANCE_REPORT.md). No paid call, remote push or cloud deployment occurred.
