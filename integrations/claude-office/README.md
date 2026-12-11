# AtlasIQ native Claude-Office integration

AtlasIQ reuses the native `Character`, `FurnitureRenderer` and `ResilientImg` React components, default room layout and selected original artwork from [W17ANT/Claude-Office](https://github.com/W17ant/Claude-Office), revision `54766ef46dc755bdcaf88cfb7e049920f61ac270` (version 1.3.0). This is a deliberately scoped adaptation of that software, rather than an independent imitation or installation of its full agent-control server.

Open `/office/` on the AtlasIQ server. The original shared intelligence workspace remains at `/`; office links return to its map, intelligence, agent details and workflows. The gateway serves the checked-in compiled frontend from `corridor_lifeline/dashboard_assets/office/`. It shares the existing authentication boundary and reads `/api/v1/office/state` every 2 seconds during recorded model work, 5 seconds when idle, or 30 seconds while hidden. Opening the office performs cached reads only.

## State and interaction

Atlas Prime represents deterministic investigation coordination. Sentinel and Auditor represent the two implemented model roles. A character works only when the backend identifies a current running investigation and the corresponding recorded unfinished operation. Historical started events, an alive worker or a completed investigation never establish present work. Daily-cap, paused, failed, unavailable and unknown states remain distinct. A telemetry error retains the last records with a warning and stops work animation.

Click a character or role card to inspect its actual state. Select a recorded investigation to retrieve its original evidence and real model-response receipts. Source services have their own health and cached-record counts; they are not additional AI personalities. Future specified roles are listed as unavailable in a secondary disclosure, and are not staffed with simulated characters. Office positions are presentation coordinates, not operational geography.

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
- Absolute artwork paths are scoped to `/office/`. The AtlasIQ entrypoint, telemetry adapter, styles, history inspector and backend projection are original integration code.

Upstream source ownership and default artwork attribution remain with W17ANT. AtlasIQ does not claim endorsement. See [independent review](../../docs/claude-office-review.md) and [verification](../../docs/claude-office-integration.md).
