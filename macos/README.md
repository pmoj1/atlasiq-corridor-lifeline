# AtlasIQ for macOS

Double-click `AtlasIQ.app` to open the existing local workspace in a native macOS window. It starts/reuses the existing loopback service using `Start Corridor.command --no-open`. The existing road-watch service may collect configured public sources while running. Quitting the window leaves that shared service running, just like the existing launcher.

This local development app depends on the AtlasIQ project and its configured Python interpreter remaining installed. It is not a standalone distributable. You can move the app, but rebuild with `./macos/build.sh` if you move the project. Building requires Apple Command Line Tools. The build uses ad-hoc signing, not Apple notarization.

Downloads use a macOS save dialog; source links open the default browser. For printing, choose **AtlasIQ → Open Workspace in Browser** (Command-B), then use the workspace’s print feature in the browser. Native print integration is not implemented. Existing source limitations, stale-data labels, local files and scoring remain unchanged.

Build: `./macos/build.sh`

Offline native-window verification: `macos/AtlasIQ.app/Contents/MacOS/AtlasIQ --smoke-test`. This displays static HTML and quits after WebKit finishes loading; it never starts the service or collects data.

## Verification on 9 December 2026

### Version 0.3.0 startup correction

After the founder reported a stuck startup screen, the native app reproduced a request timeout and a blank retry window. The wrapper now keeps WebKit drawable, reveals HTML on navigation commit, ignores canceled/stale navigation errors and retains a committed page with a dismissible error banner. The initial page request has a finite 90-second allowance: observed cold navigation took 29 seconds and an earlier response arrived after 63 seconds; the underlying cold delay is not established. Navigation metadata is recorded in `~/Library/Logs/AtlasIQ/native.log` without queries, fragments, headers or payloads.

The server preloads templates/assets before accepting requests and exposes `/api/health` with a UI-ready version. The launcher restarts an older listener only after verifying both its dashboard command and project directory, then waits for the matching ready version. Unrelated listeners are left alone. UI file edits require a local service restart; saved assessments are still read on each page load, preserving timestamp/coverage semantics. Client disconnects no longer generate a second HTTP response and cascading broken-pipe tracebacks.

Native checks exercised weather/Signals navigation, Command-R retry and forecast refresh populating charts and the location selector. Warm retry committed in 0.04 seconds and finished in 0.26 seconds. Six dashboard regression tests passed, independently repeated. Latest full suite ran 78 tests: 76 passed, two socket-binding checks were blocked by the restricted command runner. Both offline demos passed. Concurrent weather UI edits were preserved. This verifies the tested local flows, not every source endpoint or cold-start circumstance.

Version 0.2.0/build 2 was rebuilt and successfully launched through the desktop application launcher. The native window displayed the National weather desk, satellite imagery and forecast charts across the full content area; the Site imagery view was also observed loaded. Independent Swift typecheck, Info.plist lint, shell syntax and strict ad-hoc signature checks passed. Desktop file-provider metadata added a `com.apple.FinderInfo` attribute after launch; removing that attribute restored strict signature verification without changing the signed executable.

Startup now runs asynchronously without an output pipe, times out after 75 seconds and offers retry. Page-load failures and WebKit process termination also show a recovery screen. The web view uses explicit window-edge constraints. Downloads and failure recovery paths were source-reviewed but not exercised in the native UI during this session; the separate offline native smoke command remains unverified in a normal GUI launch context.

The restricted command runner still cannot launch Cocoa normally: its crash report aborts in macOS application registration at `NSApplication.shared`, before the app delegate runs. Use the desktop launcher/double-click the app for normal operation. The bundled Python suite ran 68 tests: 66 passed and two HTTP checks were blocked by the runner's socket-binding restriction. Both offline corridor demos passed (LOW 0 and CRITICAL 100).

Further retry on 9 December verified the existing 0.3.0/build 3 native window loading the satellite mosaic, 17 forecast locations, 816 hourly records, charts and road-watch panel. The launcher now requires service version `desktop-4`, replacing only a verified older AtlasIQ process so preloaded interface assets refresh. Missing forecast measurements stayed labelled Partial. The current Python suite ran 78 tests: 76 passed and two socket tests were blocked by the restricted runner; both offline demos passed. Independent review passed launcher syntax and Python compilation. The original blank-map cause was not conclusively isolated.
