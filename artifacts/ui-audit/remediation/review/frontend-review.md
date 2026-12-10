# Independent frontend remediation review

Source-only review; no browser actions, credentials, network or paid model calls. No product edits. Full Python suite intentionally not rerun while concurrent claim work is incomplete.

Verdict: no blocking defect found in the assigned formatter/deadline/render changes.

- AUD currency formatter explicitly uses two fractional digits, finite numeric values only, and normalizes negative zero. Primary assessment/brief/options and sensitivity renderers both import it. Null, undefined, NaN, infinities, numeric strings, empty strings and false display Unknown rather than zero (`dashboard_assets/formatters.js:3–8`, `mining.js:7`, `planning.js:7`). Three bundled-Node behavioral tests pass, including $0.49, $0.01, $240,000.01 and negative avoidance.
- The new formatter is first among ordered deferred classic scripts in mining.html:2, before mining/planning consumers. The end-of-body live-agent script does not use this formatter and has no ordering dependency on it. `/assets/formatters.js` is explicitly in mining_server.py's fixed asset allowlist; no dynamic-path expansion was introduced.
- Live-agent helper now supplies AbortController.signal and a 15-second deadline, clears it in finally, and reports timeout honestly (`live-agents.js:14–21`). Its periodic refresh schedules the next poll after completion/error. The existing main helper intentionally retains a distinct 90-second bound for direct-source workflows (`mining.js:17`); this is not a universal 15-second timeout claim.
- Monitor polling stores the returned snapshot and signature, then rebuilds the forecast matrix only while the intelligence view is active; elsewhere it redraws the map (`mining.js:94`). Entering intelligence explicitly renders current stored weather (`mining.js:21`). No hidden periodic matrix rebuild found in that path.
- Sensitivity generation/assessment/dirty guards remain in place (`planning.js:123–132`). Legacy corridor dashboard and cross-assessment approval/export bindings were not modified by these focused formatter changes.
- Makefile and CI both execute the new Node tests; formatters.js was added to syntax checks.

Executed using `/Users/a111/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node`: `--test tests/frontend-formatters.test.cjs` (3 passed), and `--check` on formatters.js, mining.js, planning.js, live-agents.js (all passed). Log: frontend-formatters.log. This does not substitute for browser rendering/performance or simulated network-failure acceptance tests.
