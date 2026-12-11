# Claude Office integration review

12December2026. Read-only upstream audit of [W17ant/Claude-Office](https://github.com/W17ant/Claude-Office), revision`54766ef46dc755bdcaf88cfb7e049920f61ac270`, in `/tmp/atlasiq-claude-office-upstream`. No installer, package lifecycle script, model request or runtime configuration was executed by this reviewer. Integration implementation remains pending independent review.

## Licence boundary

Upstream LICENSE grants MIT use/modification/distribution, retaining copyright and permission notice. NOTICE.md:5–8 explicitly includes original default office/furniture/effects/worker/boss/Claude sprites. NOTICE.md:18–30 excludes TV-show character sprites under `public/sprites/office/characters`, associated documentation previews, show-specific props/logos under `public/sprites/office/props`, and quoted show lines in `src/theme.ts`. Those exclusions are not cleared for redistribution by the code’s MIT label.

Required integration: vendor only positively selected original default assets/code; retain LICENSE and NOTICE plus upstream attribution/revision and copied-file manifest. Omit entire TV skin, related names/catchphrases/props/previews and any theme switch enabling it. Preserve notices even when excluded assets are omitted. Check actual vendored artifact and final bundle, not merely source settings. MIT does not grant trademark endorsement.

## Security and behavior boundary

Upstream is a separate local agent-control product, not a passive renderer. Its `server/index.js` includes sessions/transcripts/chat, prompt and permission handling, local token files, hook/A2A endpoints and optional LAN listeners. Its local threat model/token/origin protections are not equivalent to AtlasIQ’s authenticated gateway. Electron includes child processes and updates; hook installers modify tool settings. Do not import these operational capabilities or replace AtlasIQ authentication.

Required adaptation: same-origin self-hosted passive Office renderer fed only by AtlasIQ’s authenticated cached dashboard. Keep existing Host/Origin/CSRF/token/cookie guards. No upstream server, WebSocket listener, loopback fallback, token-fragment mechanism, hooks, installer, terminal/session discovery, permission dialogs, prompt submission, A2A mutation, auto-updater, external API credentials or paid-call trigger. An embedded iframe must not introduce an alternate unauthenticated telemetry path. Parent communication, if any, must use exact origin and explicit data schema; never pass credentials through URLs or broad postMessage broadcasts.

Truthfulness: upstream `src/App.tsx:876` has explicit simulation mode, but additionally its ordinary app at1350–1455 schedules random office events every60–120seconds, including fictional incidents/deploy/chat. `src/events.ts` contains random event selection. These are not actual AtlasIQ worker activity. Omit simulated/offline mock fallback, random activity, generated chatter, screenshot/video modes and query-enabled TV theme. Decorative animation may move pixels only; active/idle/error/paused/budget states must derive from actual backend records. Do not imply that a walking sprite is a running model or that collector tools are extra AI agents.

Audio: `src/settings.ts:68–74` defaults unmuted; upstream `src/sounds.ts` starts ambience after a user gesture when sound enabled. Adapted Office should remain silent unless separately opted in; no random incident cues.

## Dependencies and execution scope

Upstream package-lockv3 contains479package entries. Runtime declarations include better-sqlite3, electron-updater, express, ws and qrcode-terminal; build/dev includes React18, Electron45, Vite8, TypeScript and Vitest. The full upstream dependency surface is unnecessary for a static renderer and should not be introduced as AtlasIQ services. Prefer a narrowly pinned renderer build with retained dependency notices and reproducible source/build manifest. Lock metadata marks install scripts for electron-winstaller5.4.0 and fsevents2.3.3. No package install or lifecycle script was run, and no vulnerability scanner/advisory clearance is claimed by this initial read-only review.

## Acceptance checks for adapted implementation

1. Copied-file/bundle scan excludes restricted TV assets/text and upstream control/network/simulation entrypoints; licence/notices remain.
2. Unauthenticated `/office` and telemetry requests fail through the existing Atlas gateway; no third-party token or new unauthenticated WS/API exists.
3. No provider/collector/model invocation on Office GET/load/idle, and no extra outbound source requests beyond already authorized collection.
4. Actual running rows/events alone animate working agents; unknown/error/paused/budget states remain explicit. Disconnect retains a visible stale indication, never mock activity.
5. Inspect browser network/console and responsive rendering separately; source review alone does not prove device rendering or screenshot completeness.

No blocker to the proposed narrow default-art/native-renderer adaptation was established. Redistributing the complete upstream app or restricted skin would violate this reviewed boundary and requires a different audit/rights assessment.

## Landed integration review checkpoint

Fresh focused Office Python tests:9passed (`test_office_state test_office_gateway`), log `artifacts/claude-office/review/office-focused-tests.log`. Existing gateway authentication protects Office files and typed state API; tests cover unauthorized401, traversal, external symlink, disallowed file type, scoped CSP/frame policy and read-only405POST. State projection leaves unsupported roles unavailable, separates deterministic coordinator/collectors from2model roles, and uses current recorded operations rather than historical events to establish work.

Lead revised frontend to suspend animation after telemetry failure and expose completed-run provenance. These changes were source-inspected; browser/device rendering remains separate. Default artwork/theme subset is present; restricted character/props directories and show quotations are omitted. Remaining source comments mentioning upstream TV functionality are descriptive heritage, not a licence grant or enabled theme.

Lead explicitly authorized this reviewer’s narrow cleanup: removed5unimported control/auth modules (permissions,officeAuth,officeToken,phoneSecret,serverUrl), updated upstream manifest and rejected credential-bearing source URLs.5native adapter tests passed. No installer, server, audio or model invocation was executed.

Initial publication scan detected unignored nested node_modules; lead fixed ignore rules before publication. Fresh whole pending delta versus origin/main plus untracked nonignored files:427candidate paths,205UTF8text files,221binary files,51487865bytes considered. No runtime/DB/env/node_modules paths remain. Pattern scan found1long credential-assignment candidate in `tests/test_mining_claims.py:81`, independently classified as explicit offline fake credential fixture; no actual API-key/private-key/GitHub-token/AWS-key match established. Sanitized evidence `publication-delta-scan.json`; matched values are not logged. This is a bounded pattern/file scan, not broad secret clearance; binary screenshots were not OCR-scanned. Final compiled bundle scan pending successful lead build.

## Final packaging gate closed

Final compiled bundle `index-2QPmX4Lw.js` is220885bytes, SHA256`8e7e254674f690250ffc54e2871f68e46763fb27f5191e73f2c626d5e11ce96b`. CSS`index-B36hB-sX.css` and both HTML asset references exist. Compiled LICENSE, NOTICE.md and THIRD-PARTY-LICENSES.txt are byte-identical to public build inputs; the third-party file includes full installed react,react-dom and scheduler notices. Final JS scan again finds zero targeted upstream-socket/control/audio/restricted-cast patterns. Evidence `final-built-packaging.json`.

Additional isolated actual-built-file HTTP checks:6paths×authenticated/unauthenticated =12checks passed. Office HTML, both bundles and all3notice files return200only with a valid test session and401without; LiveAgents remains uninitialized. No model/provider request was made. Evidence `final-built-route-checks.json`. This closes the missing-notices publication gate. No unresolved blocker found within this reviewed source/licence/auth/file-scan scope. Lead’s screenshots, publication confirmation and broader full-suite verification are separate evidence; no claim of independent rendering or comprehensive secret/vulnerability clearance is made.

### Refined asset package recheck

After unused-art removal and decorative furniture pointer correction, final active bundle is`index-o6g46Htg.js`,220892bytes,SHA256`ff763dd71ffe13ded4cfe824097662c9bb65f68eec821769ac6e5e6abfbd170a`. This supersedes the previous bundle identifier above. All23required default assets (unique rendered main-room furniture, room image and3roles×4directions) exist in compiled output. All3notice files remain identical to public source and prior verified hashes. Targeted socket/control/TV-cast/audio counts remain0. Furniture interaction now requires a real callback; passive furniture no longer advertises a clickable action. Evidence `refined-built-packaging.json`. No broadened runtime or provider verification performed; packaging gate remains closed.
