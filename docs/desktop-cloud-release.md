# AtlasIQ cloud and macOS preview release

Verified 12 December 2026, Australia/Perth. GitHub hosts source, the build pipeline and downloadable DMGs. Render runs the Python backend and background services independently of the desktop app.

## Released artifacts

- [Release desktop-v0.3.0](https://github.com/pmoj1/atlasiq-corridor-lifeline/releases/tag/desktop-v0.3.0): Apple Silicon and Intel, macOS 13+, with SHA256 files.
- Public ARM64 download: SHA256 `869b8f8a23b44aef1e43f45aa9887d13e1a9942e69ce918eacc11c26876cc202`.
- Public Intel download: SHA256 `19841a620016dc1b5cec578ea3ac8063f33f4021f90064236c990991e4396485`.
- Both public files were downloaded and checked against their published checksums. The public ARM64 DMG passed `hdiutil verify`. Local builds of both architectures also passed image and ad-hoc signature checks; their hashes differ from the GitHub builds.
- Release build [48967751047](https://github.com/pmoj1/atlasiq-corridor-lifeline/actions/runs/48967751047) passed. These are development previews with ad-hoc signatures. Developer ID signing and Apple notarization remain required for trusted public installation. No Gatekeeper or certificate protection was disabled.

## Running service

[AtlasIQ cloud workspace](https://atlasiq-cloud.onrender.com), service `srv-dceiqbt9fdbs73f92gj0`, Singapore, one 0.5 CPU/512 MB instance and 1 GB persistent disk mounted at `/var/data`. Founder approved approximately US$7.25/month before tax; OpenAI charges are separate. No live DNS was changed.

The initial desktop/cloud source was published at `8a6aa0ff4acc002c1846486a8d70786d09f1a02a`, tree `8765d3b428892a053f3a1709785a14843c962c81`. Native WebKit artwork was corrected and deployed at `74d2643283e0254c1504ffb3d7d08f4da229bab2`, tree `2b2c79e7490cace53058bf2c0a79f44c6eb3838a`. Render deploy `dep-dcej0enf3r2c73ct32d0` reached live. Its two code CI runs, 48968904038 and 48968902143, passed. Later documentation commits do not change the deployed runtime.

The approved existing OpenAI connection was transferred privately into Render environment variables. Neither model credentials nor the workspace access token appear in the repository, DMGs or verification artifacts. The cloud has a fresh database; existing Mac history was preserved separately, not automatically migrated.

## Observed behavior

- HTTPS health returned 200; unauthenticated Office returned 401; authenticated Office returned 200. Ordinary login issued Secure, HttpOnly, SameSite=Strict cookies. A foreign-origin mutation was rejected with 403 without changing the setting.
- At 19:43 AWST, model monitoring was enabled and alive, with 3/8 daily attempts used and state `waiting_for_change`. Three automatic investigations completed with four provider receipts each: `217f1081fa52abf651886380ea5fe867`, `ab0fe8a6ee3ef60c25edffcef3b3e0e9`, and `7b6ee96bcb8e2cda1cb41d6df3298a60`. They analyzed real source snapshots. No external operational action was executed.
- Synthetic storage case `4c3ca2d925ea2f70a77b0daa` completed with limitations and survived redeployment. Case `14d62148b44e58889f7f53ec` ran while the native app was quit, completed with limitations, and also survived redeployment. Neither requested model calls. Physical Mac shutdown was not tested.
- Five collectors were enabled with live schedulers. Captured record counts: global 459, hazards 113, operations 24, news 500, mine forecasts 4. Four collectors reported partial coverage; hazard status was ok within its stated subset. Counts are a dated snapshot, not a promise of comprehensive coverage.
- Native app connection, normal sign-in and Agent Office worked against the actual cloud service. The artwork now renders below its former clipped strip. Characters show recorded task states; idle roles are displayed as idle.
- Existing full verification passed 441 backend/native tests, 33 packaged native assertions, syntax/OpenAPI checks and the offline corridor demo. The artwork patch passed TS/Vite, 16 Office tests, independent source review and an actual native visual check. Full Python tests were not repeated for documentation-only changes.

[Sanitized cloud evidence](../artifacts/desktop-cloud/cloud-verification.json) records the current API observations. [Independent source review](desktop-cloud-review.md) documents the earlier pre-deployment review separately.

![Actual native cloud office](screenshots/desktop-cloud-office.png)

## Setup and remaining limits

Enter `https://atlasiq-cloud.onrender.com` in the desktop client's connection screen. Use the private `ATLASIQ_ACCESS_TOKEN` from the Render service environment in the workspace login. An existing session expires on server redeployment; choose Cloud server, reconnect, sign in, then Agent Office if an old page returns an access error.

The eight-attempt policy counts failed attempts and survives restarts; it is not an account-wide monetary budget. Cloud auto-start is enabled by deployment policy. To pause it across future restarts, change `ATLASIQ_CLOUD_AUTO_AI` to false and redeploy; an in-app pause alone applies to the current process.

Persistent restart behavior was tested; provider backup restoration was not. This remains a single-workspace demonstration using one SQLite-backed instance, without enterprise identity, tenant isolation or PostGIS infrastructure. Operational inventory and financial scenarios are synthetic. Source gaps, waiting cases and failed investigations remain visible. Public commercial data permissions and the remaining master-specification architecture require further work.
