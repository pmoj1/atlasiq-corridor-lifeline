# Office rendering correction

## 13 December presentation update

The founder requested a natural office layout instead of the Fit/zoom box. The current implementation removes that toolbar, agent picker and enclosing card. The scene automatically scales to the available window dimensions; click or keyboard-select a character to inspect its records. The stable passive illustration, live actor layer and real state remain unchanged. Historical Fit/zoom verification below describes the previous presentation. Current validation:457backend tests (14.629s),23Office tests, TypeScript and Vite passed. All147manifest entries match source. Source1634b0b594186bdffd158ce1f471d81fd904a730 deployed to the existing Render service at13:32:28AWST on13December. Actual native app verified the complete room and ten characters, no Fit/zoom controls or card, automatic resize through window zoom/restore, and working Chief inspector open/close. App left on Office.

![Natural office layout in the actual Mac app](screenshots/office-natural-native.png)

Implementation: 12 December 2026. Final native verification: 13 December 2026, Australia/Perth.

The Office now uses a contained, proportional scene with Fit, zoom controls and an agent picker. The room and artwork have definite dimensions inside a 1000 × 746.68435 world. Zoom changes the whole scene together and keeps scrolling inside the office panel. Characters remain visible above furniture, with nameplates above the characters.

The previous rendering mixed an auto-sized background, canvas swapping, independently painted furniture PNGs and decorative monitor SVG overlays. The final implementation uses a normal image for the room and its passive furniture. It retains the original Claude-Office character renderer, real task-driven motion, current status, branding, live boards, case selection and inspection controls. It does not start investigations when opened.

## Passive artwork and source preservation

`office-scene.jpg` combines the original MIT room illustration with its 10 desks and eight other passive furniture pieces. The prior furniture was explicitly noninteractive and did not receive live monitor telemetry. No operational capability was removed by consolidating those pieces. Original source images, upstream source and licences remain in the repository.

The generated scene is 1508 × 1126, 511,876 bytes. Its SHA-256 is `2576189e594672096a8e7d4cf55583b6fc141cd532cf6087c312c0f2a8e64882`.

To regenerate on macOS with Node 24 and Swift:

```sh
node scripts/compose_office_scene.mjs
node scripts/compose_office_scene.mjs --check
```

The recipe comes from the pinned `ROOMS` and `ASSETS` modules, preserving painter order, display heights and feet anchors. Regeneration checks source hashes and exact output on the current platform encoder. JPEG encoders can differ between macOS versions. Cloud/Linux builds use the checked-in asset and need no Swift runtime.

Actors, nameplates, branding, live boards and record-derived state are excluded from the passive asset and remain real DOM components. No model call or customer operation is baked into the illustration.

## Verification

- Backend suite: 457 tests passed in 14.150 seconds during this repair session; no Python/backend behavior changed.
- Final Office suite: 23 checks passed, including truthful activity, movement, evidence links, answer handling and navigation.
- TypeScript and Vite build passed. JavaScript decreased from 256.11 kB to 210.60 kB after removing unused runtime furniture rendering.
- Independent review verified all 147 manifest entries and identical source/served scene bytes, plus feature preservation.
- Lead independently regenerated the asset with `--check`; its checksum matched.
- Actual browser checks found ten live actor elements, one complete scene image, zero runtime furniture layers and no document overflow. Fit, repeated zoom, contained scrolling, agent selection and inspector close worked. At 390 px the office viewport was 356 px wide with no document overflow.
- Browser checks used an explicitly synthetic offline case. No actual user case, paid model request or source refresh was submitted for QA.

![Fitted Office using an offline UI fixture](screenshots/office-fit-browser.png)

## Deployment and native acceptance

Published source `561d76e1ca534b5fb0607dbdf1768708d59aa9ff`, exact tree `eae358736244dd8f4cb12929c3b9ed82d55600d4`. Existing Render deployment: `dep-dcel5gss728c738k2ta0`.

The deployment reached live at 2026-12-12 13:58:09 UTC. [GitHub CI run 48982570353](https://github.com/pmoj1/atlasiq-corridor-lifeline/actions/runs/48982570353) completed successfully for this exact source commit.

On 13 December, the actual macOS cloud app displayed the complete room, passive furniture and all ten character bodies on initial load and three consecutive settled reloads. Zoom in, zoom out and Fit worked. Clicking Chief of Staff opened the correct inspector; closing restored the office. The app was left on the fitted Office view. Earlier unsuccessful native attempts remain historical evidence in the prior report.

Authenticated cloud read-back verified the current bundle and exact 511,876-byte scene checksum. Unauthenticated Office access returned 401. The server held 20 investigations and reported no active assignments; automatic model analysis was enabled but budget-blocked at 8/8 attempts. This verification did not submit user answers, start investigations, reset the cap or make paid model calls. Device reduced motion remained enabled.

![Actual macOS app after repeated reloads, with idle status from the cloud](screenshots/office-fit-native.png)

These checks resolve the reported rendering defect on the tested Mac. They do not constitute broad production, cross-device or Apple notarization signoff.
