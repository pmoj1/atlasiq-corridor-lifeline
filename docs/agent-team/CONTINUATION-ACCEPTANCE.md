# Continuation acceptance — 18 December 2026

Local prototype checkpoint, not a commercial-release certificate.
Current result is recorded in `AGENT-COMMS.md`; no deployment authorized.

## Local checkpoint gates

- Full Python behavioral suite on the integrated tree, with paid-provider
  environment values empty; frontend behavior, syntax, OpenAPI drift,
  offline corridor demo and diff checks.
- Real HTTP tests: per-user sessions, logout/revocation, lockout, tenant
  read/write/export/audit isolation, URL tampering, Host/Origin/CSRF,
  malformed/oversized CSV, atomic import rejection and storage rollback.
- Separate `/pilot` portal: no demo API fallback; session failure clears
  tenant state; login, manual reading, CSV rejection/import, site runway,
  export and logout inspected in a real browser against disposable fixtures.
  Runway clock must say **from measured reading**, with absolute reserve
  time, stale state and assumptions. No customer data used for testing.
- Independent HTTP and backup review; findings fixed or explicitly held.
- Public delta review excludes secrets, personal identifiers, runtime
  databases, private buyer preparation and local-only legal drafts.
- Pull current `main`, retain concurrent comms, commit only reviewed work,
  push without force and verify remote SHA/tree. Missing authentication
  blocks publication; a local commit is not a remote result.

## Commercial/customer-data release remains blocked until

1. Authorized production TLS/proxy, storage permissions, monitoring,
   resource/abuse controls and independent security acceptance are evidenced.
2. All applicable databases have an approved, coherent backup/recovery
   process: encrypted offsite storage, keys/access, scheduling/alerts,
   retention, measured RPO/RTO and authorized production restore rehearsal.
   A repository bundle is not an application-data backup.
3. Retention/deletion/offboarding, processors/model access and hosting/backup
   residency are resolved; customer inputs do not flow to paid AI by default.
4. Commercial rights and attribution are cleared for every enabled feed,
   map/tile and redistributed source; disable uncleared features.
5. Contracting entity, pilot scope, fees, evaluation method, support,
   liability and truthful privacy/terms are reviewed and agreed.
   Proposed targets/prices are not achieved accuracy, revenue or savings.
6. Website HTTPS and policies are verified without bypassing certificate
   validation. Current inspection failed hostname validation.
7. Founder separately approves any buyer list and exact drafts before
   outreach. Ranking/preparing 20 organisations does not authorize sending.

No automated guarantee of “commercial grade” follows from green tests.
Decision-support results do not authorize procurement, dispatch or spending.
