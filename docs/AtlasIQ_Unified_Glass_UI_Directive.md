# AtlasIQ unified glass interface: implementation directive

## Founder correction and required outcome

The minimal redesign left inconsistent destinations: Overview, Investigations and Office use the newer interface, while Map, Operations and secondary links can open the older shell. Correct this across the entire application. Do not declare completion after polishing only the opening screen.

Create an original AtlasIQ interface with an Apple-inspired aesthetic: translucent materials, softly blurred backgrounds, rounded glass controls, clear typography, restrained depth and smooth responsive scrolling. Keep the AtlasIQ navy/gold identity and virtual office. This is an application redesign, not an Apple product replica or a claim of Apple endorsement.

Use this document as the working implementation specification. Read the current README, AGENTS.md, status, existing minimal directive and relevant source before changing code. Preserve existing working behavior and user changes. GitHub remains the source of truth; publish verified increments under the existing authorization and update the existing cloud service without adding services, changing DNS or raising model budgets.

## Non-negotiable consistency

Every primary and secondary destination must use the same navigation structure, active state, logo, type scale, background, surfaces, buttons, inputs, menus, dialogs, spacing and status semantics. A user clicking Map, Operations, Continuity, Contingencies, Reports, Sources, Workflows, Agent settings or assessment tools must not encounter the previous sidebar or a different visual product.

Use one reusable shell/navigation implementation and one shared token/style source wherever feasible. Both the React office workspace and existing operational pages must consume those shared assets. Preserve their compatible runtimes and backend logic; a framework rewrite is not required. Do not embed the old application in a conspicuous iframe or stack two sets of navigation to conceal the inconsistency.

Audit all destinations, including indirect links in source cards, the office inspector, workflow actions, reports, model settings, login and exports. Keep valid old URLs/deep links working while showing the unified interface. Navigation history, reload, current selection and active-tab indication must remain accurate. External evidence opens as an external source, not as an internal AtlasIQ tab.

## Visual system

Build a quiet, layered dark interface with these foundations, refining exact values after rendered checks:

- Canvas: deep blue-black around `#08131f`, with a restrained static atmospheric blue/gold background behind the workspace.
- Glass surface: navy/slate with sufficient opacity for readable text. Use backdrop blur and the WebKit-prefixed equivalent on navigation, floating controls, menus and dialogs. Use near-opaque content surfaces for dense tables, financial data and reading.
- Text: soft white around `#eef3f8`; secondary text around `#afbfce`. Status colors remain distinct from the warm gold primary action.
- Accent: AtlasIQ gold around `#e5bc78`; keep strong contrast on both filled and glass controls.
- Edges: subtle translucent light borders and a small inset highlight. Use restrained shadow to distinguish floating layers rather than heavy shadows on every row.
- Radii: approximately 12–16 px for controls, 18–24 px for surfaces, and pill shapes for navigation/status where appropriate. Dialogs use consistent larger corners.
- Type: the system sans-serif stack, including the native macOS system font when available. Reuse licensed assets as needed; do not download proprietary Apple fonts. Body copy should normally be 14–16 px with readable line height; dense metadata should remain legible.
- Layout: common content margins, header height, page titles, section rhythm and responsive breakpoints. No all-caps labels or decorative metric grids by default.

Use backdrop blur selectively. Do not blur text or the entire content layer. Supply an opaque fallback when backdrop filtering is unavailable. Honor reduced transparency or increased contrast preferences when supported, and keep a practical readable fallback in all browsers.

## Scrolling and motion

Interpret “morphic scrolling” as polished native scrolling and gentle material transitions: a frosted sticky header, restrained hover/press states, smoothly expanding details and stable content during navigation. Do not hijack wheel/touch events, create scroll traps, implement endless parallax or force animated page travel.

Keep keyboard scrolling, trackpad inertia, browser find, native scrollbars and anchor navigation working. Respect reduced motion; disable decorative transitions and smooth scrolling under that preference. Do not use permanent animated gradients, pulsing indicators or progress animations to suggest agents are working when they are idle.

## Common navigation and screens

Keep five main destinations: Overview, Map, Investigations, Operations and Office. Put Sources, Continuity, Contingencies, Reports, Workflows and model/agent settings in a consistent secondary menu. Preserve assessment-specific tools and all existing functional links. A secondary destination must have a clear current-location label even when it is in More.

### Overview and investigations

Preserve the functional Answer questions → Save answers → Resume/follow-up workflow. Keep the user's question and next action first. Use Findings, Sources and Activity tabs with the same glass segmented controls as other screens. Do not return to giant diagnostic panels.

Show “Needs your answer,” “Waiting for sources,” “Usage limit reached” and genuine failures distinctly. Keep missing shipment facts separate from unavailable source evidence. User answers remain attributed statements; unknown remains unknown. Preserve stale-edit checks, durable idempotency, saved drafts, bounded follow-ups and the existing daily allowance.

Keep source/time provenance accessible. Summaries should stay concise; raw payloads, internal prompts, long identifiers and full traces remain behind explicit technical details. Do not truncate material warnings or financial assumptions merely to make a screenshot cleaner.

### Map and sources

Retain the genuine MapLibre/deck.gl map, layer controls, source inspections, geographic regions, bookmarks, selections and coverage. Use glass floating controls and the common inspector/drawer vocabulary. Do not replace functioning geospatial tools with decorative maps.

Source availability, timestamps and coverage remain visible. Basemap global detail is separate from operational overlay coverage. Failed flood polygons or unavailable feeds stay honestly unavailable. Test expanded map controls, source dialogs, popups and dropdowns for stacking above glass layers and for touch/keyboard access.

### Operations, continuity and contingencies

Use the same shell and design system for sites, resources, suppliers, shipments, dependencies, scenario inputs, charts, tables and contingency comparisons. Dense content can remain dense where useful, but typography, control design and page structure must match the rest of AtlasIQ.

Keep backend calculations authoritative; retain units, currency, assumptions, synthetic labels, recalculation state, error handling and exact-assessment human decisions. Do not hide working tools to achieve visual consistency. Preserve chart/table scrolling within their containers without horizontal page overflow.

### Reports, workflows and settings

Apply the common shell and control styles to reports/exports, the existing workflow editor and run history, source configuration and model controls. Keep code/JSON editors only where the existing tool requires them; put explanation and validation in plain language. Do not invent a visual workflow engine or account capability that is not implemented.

Keep API keys masked and outside source/assets/screenshots. Preserve authentication, same-origin/CSRF checks and existing normal login behavior. Redesign the login panel using the same materials rather than introducing a second login system.

### Virtual office

Keep the branded artwork, characters, role selection, current tasks, real recorded handoffs, reduced-motion control and licensing notices. The office is the expressive center of the product; its surrounding controls and navigation still use the common glass system.

Do not apply blur to the office artwork, distort scene proportions, cover character controls with glass overlays or replace genuine task-driven movement with random activity. Test native WebKit image sizing and every parent layout that can override the upstream renderer's styles.

## Engineering approach

Inventory the current routes and shared DOM hooks first. Build shared design tokens, reusable navigation and material primitives. Integrate both application entrypoints with them, then restyle all destination-specific elements. Keep stable element IDs used by current logic or update callers and tests together. Eliminate conflicting legacy layout/media rules rather than piling up unreviewed overrides.

Preserve map canvas sizing and resize notifications, chart rendering, workflow mounts, dialogs, event handlers, exports, browser history and source attribution. Avoid adding a framework, UI service or large dependency for this visual work. Lazy-load heavy features where already supported; do not introduce polling storms, new feed collectors or paid AI calls for appearance testing.

Keep changes isolated from runtime databases and private configuration. Use clearly labelled synthetic fixtures for interactive checks. Existing real records may be inspected read-only, but do not submit fabricated facts into the founder's actual investigation.

## Acceptance checklist

Produce a route-by-route verification matrix, not only screenshots of Overview and Office. Check at least:

1. Overview → Map → Investigations → Operations → Office → Overview.
2. Every secondary menu destination, including Workflows, Reports, Sources, Continuity, Contingencies, model/agent settings and assessment tools.
3. Direct links, reload, Back/Forward, active navigation and retained case selection.
4. Existing answer dialog, partial save, unknown choice, saved-state recovery and honest budget handling.
5. Map layer/source controls, regional navigation and inspector; scenario recalculation, comparison and approval controls; workflow editor/run controls and report export access.
6. Desktop browser and native macOS WebKit; widths 390, 768, 1280 and 1440; no clipped dialogs, hidden primary controls, broken images, overlapping menus or horizontal page overflow.
7. Keyboard navigation, visible focus, contrast, reduced motion, readable glass fallback and background blur without blurred content.
8. Existing meaningful frontend regressions, TypeScript/build and required backend checks for any behavioral changes. Report actual commands/results only.

The release passes only when every accessible AtlasIQ destination visibly belongs to the same interface and the existing end-to-end tools still work. Do not describe a CSS-only opening-page refresh as a unified application.

## Deliverables

- This Markdown directive, saved in the repository and as a downloadable local file before product implementation.
- Implemented shared shell, glass design system and updated destination styling.
- Updated screenshots covering both new workspace screens and formerly old-shell screens.
- Route/feature mapping, actual test results, remaining limitations and rollback notes.
- Updated status and decision records; reviewed GitHub publication and verified deployment to the existing service under prior authorization.

Complete the authorized implementation and verification. Ask only for a missing decision that materially blocks delivery. Do not buy services, change DNS, reset AI limits, weaken OS/browser protections or claim Apple notarization as part of this redesign.
