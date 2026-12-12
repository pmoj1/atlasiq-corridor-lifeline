# AtlasIQ native Claude-Office integration

AtlasIQ reuses the native `Character`, `FurnitureRenderer` and `ResilientImg` React components, default room layout and selected original artwork from [W17ANT/Claude-Office](https://github.com/W17ant/Claude-Office), revision `54766ef46dc755bdcaf88cfb7e049920f61ac270` (version 1.3.0). This is a deliberately scoped adaptation of that software, rather than an independent imitation or installation of its full agent-control server.

Open `/office/` on the AtlasIQ server. The original shared intelligence workspace remains at `/`; office links return to its map, intelligence, agent details and workflows. The gateway serves the checked-in compiled frontend from `corridor_lifeline/dashboard_assets/office/`. It shares the existing authentication boundary and reads `/api/v1/office/state` every second during active work, every four seconds when idle, or every thirty seconds while hidden. Opening the office performs cached reads only.

## State and interaction

The Chief of Staff supervises coverage and corrective review above Atlas Prime scheduling. The office draws only backend-supported specialist executors; each role card and task records whether execution is deterministic, source/tool based or model reasoning. Sentinel/Auditor paid analysis remains separately bounded by the existing live-agent allowance. A character works only when the backend identifies a current running investigation and the corresponding recorded unfinished operation. Historical started events, an alive worker or a completed investigation never establish present work. Daily-cap, paused, failed, unavailable and unknown states remain distinct. A telemetry error retains the last records with a warning and stops work animation. Original default-skin walking frames and short position interpolation represent actual active-task transitions or newly recorded task handoffs. Recent completed handoffs are labelled as recorded events, never current work; selected historical cases never drive office motion. Reduced-motion preferences disable movement by default; an explicit Enable office motion control permits a page-only override without changing the device setting.

Use the Chief of Staff control panel to submit a brief, select a persisted investigation, inspect question coverage, assignments, revision decisions and recorded briefings, or pause/resume/cancel work. Opening the office remains read-only; execution begins only through an explicit action. Click a character or role card to inspect its actual state. Select a recorded investigation to retrieve its original evidence and real model-response receipts. Source services have their own health and cached-record counts; they are not additional AI personalities. A role without an implemented executor remains unavailable and is not staffed with a simulated working character. Office positions are presentation coordinates, not operational geography.

Model execution, source collection, human review and daily limits remain managed by AtlasIQ. No extra paid request is made merely to display activity. Model automation may be enabled while the current daily limit is exhausted.

## Build and test

Use Node 24 and a normal working npm installation. Dependencies are pinned in `package-lock.json`.

```sh
cd integrations/claude-office
npm ci --ignore-scripts --no-audit --no-fund
npm test
npm run build
```

The build runs TypeScript checking and Vite, emits only the office frontend, and copies `public/` into the gateway's office asset directory. The public directory contains the upstream MIT licence, NOTICE and full bundled React/ReactDOM/scheduler licences so they survive every build. No Electron, upstream Express server, hooks installer, terminal process controls or native database dependency is installed. Dependencies under `node_modules/` are ignored and must not be published.

The current frontend keeps compatible React 18.3.1, TypeScript 5.5.3 and upstream Vite/plugin versions. It does not replace the existing AtlasIQ Python backend or map workspace. The cloud image already copies the compiled office assets with `corridor_lifeline/`; it does not need Node at runtime. Cloud/container operation is a separate unverified release gate.

## Attribution and modifications

- [LICENSE](LICENSE) retains W17ANT's MIT copyright and permission notice.
- [NOTICE](NOTICE.md) documents exclusions, including the restricted television-show character/prop skin and quotations. Those excluded assets and theme are not distributed here.
- [UPSTREAM.json](UPSTREAM.json) pins the upstream revision and hashes copied source originals. [MANIFEST.json](MANIFEST.json) records the adapted source/assets and their hashes.
- `theme`, `season`, `incident`, `walk` and labels use operational defaults. Random desk turns, ambient office simulations, generated chatter, show theme, sound, socket/mock fallback, shell commands, prompts and permission handling are not mounted.
- AtlasIQ wall branding, supervisory signage and a backend-fed operational wall display are included.
- Absolute artwork paths are scoped to `/office/`. The AtlasIQ entrypoint, telemetry adapter, styles, history inspector and backend projection are original integration code.

Upstream source ownership and default artwork attribution remain with W17ANT. AtlasIQ does not claim endorsement. See [independent review](../../docs/claude-office-review.md) and [verification](../../docs/claude-office-integration.md).

## Chief of Staff interaction contract

The control panel uses authenticated `/api/v1/chief/investigations` list/create and per-case detail, `/control` and `/input` endpoints. New briefs are limited to 2,000 characters. Submission intent keys remain stable for failed retries of unchanged input, preventing a network retry from creating duplicate work. The server remains authoritative for task ownership, budgets, leases and review decisions.

Cases waiting for evidence, human input, budget or paused execution offer **Recheck current cached evidence**. This reads existing server caches, records revised case input and leaves the investigation paused until explicit Resume. An optional saved assessment identifier is offered only for a mining case. Pause prevents new tasks; an already-issued model request may still finish. Cancel stops subsequent operations where possible. No extra allowance or hidden model replay is created by these controls.

The office's moving characters show only the current backend roster. Selecting historical case events does not make historical agents work again. Newly observed assignment/completion/review events can produce a brief movement labelled Recorded handoff; their completed state never changes the count of currently working roles. Previously seen event identifiers are retained in a bounded set to prevent history-window replay.
