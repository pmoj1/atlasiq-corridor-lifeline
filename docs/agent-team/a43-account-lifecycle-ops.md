# A43 — Pilot account lifecycle operator operations (backend/CLI only)

**Status:** Completed in the A43 backend lane (SYNTHETIC/LOCAL temporary databases only; no deployment, DNS, secrets, spending, signups, provider calls, package installs or buyer contact). **Frontend/UI account-management surfaces are deferred to Codex**; no frontend/UI/styles/templates were changed. This is not a production or compliance sign-off; account/tenant deletion, retention/redaction and external immutable audit logging remain open founder/ops gates.

- **Claim:** `docs/agent-team/AGENT-COMMS.md` 2026-12-20 07:38 AWST; `TASK-BOARD.md` row 49.
- **Scope:** `corridor_lifeline/tenant_auth.py`, `corridor_lifeline/pilot_admin.py`, new `tests/test_pilot_account_lifecycle_ops.py`, this document, AGENT-COMMS/TASK-BOARD. `mining_server.py` was **not** changed; operator CLI is sufficient and existing HTTP login/session behavior is unchanged.
- **Gap source:** A40 found no password-change, user-disable or session-revocation capability; A38 lifecycle/offboarding notes remain accurate that tenant/user deletion and retention tooling do not exist.

## Operator CLI commands

All commands are tenant-scoped and take `--tenant-id` plus `--email`; passwords are read only from hidden `getpass` prompts (never CLI argv, environment variables, logs or JSON output). Run from the repo root with the project Python, e.g. `python -m corridor_lifeline.pilot_admin --data-dir output/mining ...`:

| Command | Behavior | Output (JSON, no secrets) |
| --- | --- | --- |
| `reset-password` (alias `change-password`) | Prompts for a new password twice (12+ chars / ≤4096 bytes), updates the PBKDF2 hash, clears lockout counters (`failed_attempts=0`, `locked_until=0`), revokes **all** non-revoked sessions for that user, records `password_reset` audit event. Existing sessions for that user stop resolving; old password fails; new password works immediately. Mismatched prompts or invalid password abort with exit 2 and no changes. | `{"status":"password_reset","user_id":...,"tenant_id":...,"email":...,"sessions_revoked":N}` |
| `disable-user` | Sets `disabled=1`, clears lockout counters, revokes all non-revoked sessions for that user, records `user_disabled` audit event. Login attempts for a disabled user (correct or wrong password) fail with the exact generic `Invalid email or password`; dummy-hash verification equalizes work; no lockout counters mutate; no session is created. Idempotent re-disable reports `already_disabled: true` and revokes any residual sessions. | `{"status":"disabled","user_id":...,"tenant_id":...,"email":...,"already_disabled":bool,"sessions_revoked":N}` |
| `enable-user` | Sets `disabled=0`, clears lockout counters, revokes any residual sessions only if the user was actually disabled and records `user_enabled` audit event. Re-enable restores the existing password; an idempotent enable of an already-active user does not log out active sessions. | `{"status":"enabled","user_id":...,"tenant_id":...,"email":...,"already_enabled":bool,"sessions_revoked":N}` |

`create-tenant` and `create-user` behavior/output is unchanged. Failures exit 2 with a generic `Not changed: User not found` (or create error) on stderr and never print passwords/hashes. No `--password` option exists; passing one is an argparse error.

## Security / isolation properties

- **Cross-tenant isolation:** Every lifecycle target lookup uses `WHERE tenant_id=? AND email=?`. Using tenant A's ID with tenant B's email is indistinguishable from a missing email (`AuthError("User not found")`, CLI exit 2) and modifies zero users/sessions/audit rows for tenant B; B's password and existing session keep working. Malformed/None/whitespace tenant or email inputs fail the same generic way. Audit events are stored with the target's real `tenant_id`/`user_id` and only appear in that tenant's audit view.
- **Session revocation:** `reset_password` and `disable_user` update `sessions SET revoked=1 WHERE user_id=? AND revoked=0` inside the same `BEGIN IMMEDIATE` transaction as the user update and audit row; failures roll back. PBKDF2 hashing in `reset_password` runs before the write transaction/lock (consistent with A27).
- **Disabled cannot authenticate or linger:** `authenticate()` rejects disabled rows generically before password/lockout success; `resolve_session()` joins `users` with `AND u.disabled=0`; `require_tenant()` rejects a disabled user's principal. Even a manually un-revoked stale session row cannot resolve while disabled, and is revoked on enable.
- **No enumeration / existing login behavior:** Disabled login uses the configured dummy hash, raises the same `Invalid email or password` string as unknown/wrong credentials, records neutral `login_failed` detail `credentials_rejected` (no "disabled" wording), does not alter lockout counters and creates no session. Existing valid-user login, lockout, expiry, logout, PBKDF2-outside-lock and HTTP `/api/pilot/*` behavior tests remain green. `_principal` shape is unchanged.
- **Audit:** Auth audit rows are hash-chained (A27) and events are `password_reset` (detail `{"sessions_revoked":N}`), `user_disabled` (detail `{"already_disabled":bool,"sessions_revoked":N}`), `user_enabled` (detail `{"already_enabled":bool,"sessions_revoked":N}`); details contain only bounded counts/flags, no passwords, emails or raw tokens. `verify_audit_chain()` remains `ok` after lifecycle operations.
- **Schema migration:** `users` gains `disabled INTEGER NOT NULL DEFAULT 0`. Existing databases are migrated in `TenantAuthStore.__init__` via `ALTER TABLE users ADD COLUMN disabled INTEGER NOT NULL DEFAULT 0` before use; old users default enabled (0) and existing legacy login works. Existing auth-audit hash-chain backfill behavior is unchanged.

## Explicit non-goals / open limits

- No frontend/UI account-management screens, no new HTTP admin route, no role changes for operator commands (CLI filesystem/service access is the operator authority), no tenant/account deletion/erasure tool, no password self-service/reset-token/email flow, no password history/expiry, no force-logout-all-tenant command.
- Passwords/hashes/tokens remain in local private `0600` SQLite under `0700` dirs; no secrets were read, printed, logged or placed in argv/chat. Tests use synthetic accounts and disposable temp dirs only.
- No deployment/DNS/secret/spend/signup/provider call/package install/buyer contact occurred. Existing account/retention/offboarding gates (A38/A40) remain open; this lane adds operator lifecycle operations only.

## Verification

- New focused tests: `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' <project-python> -m unittest tests.test_pilot_account_lifecycle_ops -v` → **12/12 pass**. Covers store reset/disable/enable, multi-session revocation, lockout clear, generic disabled errors/dummy hash/no lockout mutation, stale-session/require_tenant denial, idempotence, cross-tenant no-op/generic errors with row/session snapshots, legacy schema migration, hidden-prompt CLI success/mismatch/invalid password/alias `change-password`/cross-tenant CLI errors, and live HTTP service login/session integration through CLI ops.
- Focused existing regression + full suite counts on the final rebased tree are recorded in the A43 DONE entry in `AGENT-COMMS.md` (exact command/counts/SHA). Node frontend tests were not run locally on this Mac (no Node runtime); no frontend files were changed.
- `py_compile` and `git diff --check` clean. Synthetic/local temp DBs only.
