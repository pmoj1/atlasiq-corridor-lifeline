# Claude-Office integration and verification

Date: 12 December 2026, Australia/Perth. Upstream: https://github.com/W17ant/Claude-Office at `54766ef46dc755bdcaf88cfb7e049920f61ac270`, version 1.3.0.

## Implemented

The native React character/furniture renderer and selected original MIT artwork are self-hosted at `/office/`. The AtlasIQ shell has an Agent command centre link, and the office links back to the existing global map, intelligence, agent details and workflow views. The original Python services, mining continuity calculations, human reviews and map functionality remain in place.

`GET /api/v1/office/state` projects cached telemetry without provider refresh, model invocation, control commands or snapshot mutation. Atlas Prime is deterministic coordination; Sentinel and Auditor are the two implemented model roles. Current persisted operation events establish working state. Unknown, failed, capped and paused execution stays visible. Six additional specified roles remain unavailable and appear only in a secondary disclosure. Source monitoring services have separate health/counts and are not described as AI models.

Select a character/role to inspect state, or select an actual historical investigation to retrieve its evidence and provider-response receipts. Web-only source links reject credentials and executable URL schemes. Telemetry failure retains last records with a visible warning and suspends work animation.

The upstream server, Electron, hooks, terminal prompts, permissions, socket/mock fallback, fake incidents/chatter, random breaks, audio and excluded television-show skin are not mounted. Upstream MIT/NOTICE, bundled React dependency licences, exact package lock and copied-file hashes are included. Scoped inline styling is allowed only on the office asset route for native React sprite positioning; scripts and connections remain same-origin. Office files and API use existing access control, Host checks and demo sessions. Other API routes retain the stricter CSP.

## Verification

- Full Python regression suite: **345 tests passed**. Focused independent Office suite: **9 passed** (8 projection/lifecycle tests plus gateway integration).
- Existing frontend regressions: **26 passed**. Native office adapter: **5 passed**, including authoritative working state, idle/failure/cap, poll cadence and source URL restrictions.
- TypeScript check and Vite production build passed. The initial build caught a partial removed upstream font import; it was fixed before the successful build. Office uses AtlasIQ's existing self-hosted font.
- Python/JavaScript syntax checks, exported OpenAPI drift and offline corridor demonstration passed. The new state endpoint is included in the actual exported API contract.
- Gateway tests cover unauthorized 401, authenticated files/state, traversal, escaping symlink, unapproved file type, scoped CSP/frame headers and read-only POST 405.
- A real SQLite worker with an injected provider callback tested Sentinel active during a completed evidence read, transition to Auditor, and all roles idle after completion. This is an offline behavior test, not an additional paid run.
- Browser: native office rendered at 1440×1000 desktop and 390×844 mobile; no broken loaded images or page horizontal overflow at those checks. Actual latest completed run `31bb2cd82add2d0e7c2275046bed2336` opened with four real response IDs/usage and original evidence. Global/Australian maps and existing agent workspace remained accessible. A pre-existing MapLibre missing `circle-11` style-image warning appeared; the observed basemap and overlays rendered.
- Captured four current screenshots under `docs/screenshots/`, plus mobile Office evidence under `artifacts/claude-office/lead/`. The browser debugger briefly stalled during agent-dashboard capture; that screenshot was saved, and a fresh office tab restored normal operation. Temporary viewport overrides were reset.

Commands and output: `artifacts/claude-office/lead/`; independent audit: [claude-office-review.md](claude-office-review.md). These checks establish the local scoped integration, not production or cloud readiness.

## Actual runtime at verification

The local main service runs on port 8780 with the existing persistent data outside the checkout. Five source-monitoring services remained enabled; some sources reported partial availability. The existing automatic model policy remains enabled at **8 attempts per UTC day**, with **8 used**, including failures. The office shows capped roles rather than invented work. The quota resets at UTC midnight (08:00 AWST); no reset or cap increase was made for the office integration. Restart clears current-process model access verification, so the connection correctly reports configured/unverified while historical successes remain readable.

The latest automatic run at 04:49:44–04:50:03 AWST completed with four recorded receipts within the previously authorized limit. No additional paid screenshot/test run was requested. The existing model/scheduler remains responsible for future changed-feed investigations within that cap.

## Publication and remaining limits

The full completed source, tests, dependency locks, licences, documentation and evidence were published to [GitHub main](https://github.com/pmoj1/atlasiq-corridor-lifeline/commit/fc7a76afc7df54a07ed1bf04235f59022839e16c). An independent git fetch confirmed the published tree `ed559df2b7cca8af08dc49112cb5ee9d3b77f94d` exactly matches local tested checkpoint `aba28c1471e16c23b482f8aa46163f28dbe0ea2f`. Both main and the named Office branch received the snapshot without force. Four updated screenshots and the detailed README are included; the repository About description was updated. GitHub Actions completed successfully for both the published main and Office branch ([main CI run](https://github.com/pmoj1/atlasiq-corridor-lifeline/actions/runs/48876838571)). This is repository publication, not hosted deployment.

This remains a controlled single-workspace demonstration using SQLite and a shared-token gateway. No PostgreSQL/PostGIS, distributed production runtime, customer fleet/inventory feeds, verified rail operations or enterprise identities are added by this integration. No hosting, DNS or purchases were changed. Exact subdomain and domain control still need verification before deployment.
