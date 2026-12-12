# AtlasIQ: minimal interface redesign and human-input workflow

## Assignment

Redesign the existing AtlasIQ application into a calm, clear operational intelligence workspace. Keep the same working system, global intelligence and mining capabilities, genuine AI workflows, maps, calculations, evidence, human approvals and virtual office. Simplify how people use it and how much appears at once.

Act as the product designer and implementation team. Inspect the authoritative GitHub repository, README.md, AGENTS.md, agents/STATUS.md and existing master specifications before editing. Use the actual application and API contracts as evidence of what exists. Implement and verify the redesign when this directive is invoked for development; do not stop at mockups or another plan.

This directive supersedes earlier requests for dense default layouts. It changes presentation and navigation, while preserving the functional and engineering requirements. Do not claim unfinished capabilities already exist. Respect existing authorization boundaries for publishing, deployment, paid usage and external actions.

## What is wrong today

The founder's screenshots show a long page of repeated warnings, task events, raw JSON, technical review defects and agent terminology. The primary question and next action get lost. A case can say “needs human input” without providing a way to enter that input. The persistent execution inspector competes with the investigation itself.

The Tanzania mine-to-port example exposes two different problems:

- The user has not provided shipment facts such as the mine, receiving port or terminal, route, departure date, cargo, packaging, loaded axle weights and delivery arrangements.
- An agent returned no source evidence identifiers. This is an evidence or system problem; the user must not be asked to invent identifiers or repair internal agent output.

Treat these separately. Do not disguise a failed research step as a missing user answer. The exact questions must come from the selected case and its requirements, rather than a fixed form shown for every investigation.

## Design direction

Retain AtlasIQ's dark navy identity, warm gold action color, restrained surfaces and recognizable branding. Make the virtual office the expressive visual feature. Keep the surrounding interface quiet, with comfortable spacing, readable type and short labels. Preserve clarity and useful content rather than shrinking text to fit everything.

- Use one primary action per active view or task.
- Prefer a short summary, then optional detail.
- Use consistent headings, controls, spacing, status colors and dialogs across every page.
- Keep operational units, timestamps and important uncertainty visible where decisions depend on them.
- Replace repeated technical paragraphs with specific, contextual explanations.
- Hide raw payloads, internal identifiers, full tool traces and revision logs behind an Advanced or Technical details disclosure. Retain access for inspection and export.
- Avoid nested panels, decorative charts, giant metric grids, duplicate navigation and permanent sidebars that repeat the main content.
- Do not use color alone to communicate status.

## Navigation and page structure

Use a compact shared navigation with five main destinations:

1. **Overview** — what changed, what needs attention and current investigations.
2. **Map** — the existing interactive global intelligence map and source layers.
3. **Investigations** — ask a question, follow progress, answer requests and read findings.
4. **Operations** — existing sites, shipments, dependencies, continuity, scenarios and financial exposure, organized with tabs.
5. **Office** — the branded virtual agent office.

Keep Workflows, Reports, Sources and Settings reachable through clearly labelled secondary navigation. Preserve working links, bookmarks, exports, deep links and context between pages. Provide a destination mapping for all existing features before moving them. An existing feature may move into a tab or drawer; it must not disappear.

### Overview

Show a brief operational summary, an attention list and recent investigation results. Put **Needs your answer**, **Needs approval**, **Investigation failed** and **Source unavailable** into distinct categories. Each item must open the relevant case or decision directly. Avoid empty cards and invented financial totals.

Make **New investigation** easy to find. Do not make users understand agent configuration before asking a question.

### Investigations

Use a compact investigation list and a focused case workspace. The main view should show:

- The user's question and relevant site or shipment.
- A clear status and one sentence explaining the current state.
- The next available action.
- The answer so far, or a concise progress summary.

Provide secondary tabs for **Findings**, **Sources** and **Activity**. Keep the detailed execution inspector closed until requested. Use a drawer for an individual source, task or agent. Preserve selected case and tab during refresh and navigation.

Use plain status labels: Queued, Investigating, Checking findings, Needs your answer, Waiting for sources, Needs approval, Ready, Incomplete, Failed, Paused and Cancelled. Map these accurately to backend states. “Ready” must not conceal unresolved requirements or limitations.

### Human-input flow: required priority

Replace the dead-end “needs human input” experience with a complete interaction:

1. Show a prominent **Answer questions** action beside the case status and in Overview.
2. Open a short form explaining what is missing and why it matters. Group related questions; ask only relevant unanswered questions. Prefill facts already supplied and preserve drafts.
3. Let the user mark a genuinely unknown detail as **I don't know**. Explain whether that limits the answer, requires another source, or permits a clearly labelled general assessment.
4. Separate **Information we need from you** from **Evidence AtlasIQ could not obtain**. Explain provider outages, coverage gaps, validation failures and exhausted limits without technical jargon.
5. Use **Save answers** and **Save and resume** with distinct behavior. Before resuming paid analysis, show whether an additional paid attempt is required and enforce the existing allowance. Do not silently increase limits or replay completed calls.
6. Store answers durably against the case and applicable requirement, including author/source, time and revision. User statements remain user-provided; they do not become independently verified facts.
7. Replan or revise affected tasks using the new inputs. Preserve accepted unaffected outputs and prior history. Resume within existing budgets; if exhausted, explain the actual permitted next step rather than resetting counters.
8. Confirm saved state, show the next task and recover it after reload. Prevent duplicate submission and handle stale edits, authentication expiry, failed saves and network loss.

Audit the current input endpoint first. The existing cached-evidence recheck does not establish support for free-text answers. Implement any missing backend contract, persistence and validation needed for this flow. Do not create a frontend-only answer box.

For the Tanzania example, present the actual missing shipment details as normal questions. Keep the missing evidence-identifier defect in system diagnostics and show a truthful source-gap summary to the user. Never promise a route-specific conclusion from unrelated Australian feeds. If only a general assessment is possible, label it and offer it separately from a verified shipment assessment.

### Findings and sources

Lead with the answer, then the main risks, affected operation and practical next steps. For a long answer, show a short initial summary with expandable sections. Recommendations must carry material assumptions and evidence links. Keep missing evidence and unsupported conclusions explicit.

Use readable source titles, provider, event/observation time where available and freshness. Keep retrieval time separate from event time. Expand a source to inspect its identifiers, recorded snapshot and provenance. Do not repeat the same warning after every paragraph.

### Virtual office: retain and improve

Keep the existing office artwork, AtlasIQ wall branding, Chief of Staff, Atlas Prime and specialist characters. Office remains a first-class destination, available directly from an investigation.

- Show a compact status strip: current work, waiting requests and connection state.
- Selecting a character opens a small drawer with their role, current task, last result and relevant investigation link.
- Make the office and investigation workspace share selection and backend state.
- Show genuine task-driven movement and clearly labelled recorded handoffs. Idle characters remain idle. Historical selection must not trigger fake work.
- Respect reduced motion and retain an explicit animation preference.
- Keep the full event log in Activity rather than permanently beside the office.
- Fit artwork correctly in macOS WebKit and browsers; preserve scene proportions and character positions.
- Do not remove upstream artwork attribution or licensing notices.

### Map and operations

Keep MapLibre/deck.gl and working map interaction. Use a collapsed layers drawer, search, geographic navigation and a compact selected-record inspector. Retain global navigation and Australian basemap detail, while stating the actual coverage of each operational source. Missing flood polygons remain unavailable; point events must never be drawn as invented perimeters.

Group operations into useful tabs such as Sites, Shipments, Continuity and Scenarios. Keep backend calculations authoritative. Show financial exposure, cost and potential avoidance with units, currency, assumptions and synthetic labels. Retain contingency comparison and recorded human approval. Approval of an analysis is distinct from authorization for a purchase, dispatch or external message.

## Engineering constraints

Reuse compatible existing frontend and backend technologies. Build a shared component and token system incrementally; do not replace the whole stack or add infrastructure merely for a visual refresh. Keep existing authentication, CSRF/origin checks, persistence, collectors, model receipts, cancellation and cost controls.

All functional controls must use real endpoints. Missing APIs must be implemented and tested or reported as unavailable. Never invent live data, activity, percentages complete, costs, sources or successful results. Show concise loading, empty, disconnected, stale, error and permission states. Move full diagnostics into inspectable detail without hiding a material blocker.

Avoid collecting additional live data or paid model calls just to populate screenshots. Use clearly labelled fixtures for UI tests and existing recorded cloud evidence where suitable. New research providers or permissions require an explicit scope decision; do not treat this redesign as authorization for unrestricted browsing agents.

## Verification and acceptance

Deliver a working connected redesign, then report what was actually verified. Check desktop browser and native WKWebView, plus widths of 390, 768, 1280 and 1440 pixels. Verify keyboard navigation, visible focus, accessible labels, contrast, dialogs and reduced motion. No clipped office, overlapping controls, unreadable small text or horizontal page overflow.

Run existing appropriate regression checks and add meaningful tests for new answer submission and task-resume behavior. Test incomplete answers, unknown values, exhausted budgets, duplicate clicks, failed persistence, expired authentication, reload recovery and unrelated-case isolation. Never report a test as passed unless it ran.

The redesign is accepted only when:

- A first-time user can start an investigation without learning internal agent terminology.
- A blocked case states the specific next action near its status.
- A user can answer relevant questions, save them and resume affected work through the backend.
- Missing user facts and unavailable external evidence are distinguished.
- Findings and sources are easy to reach without scrolling through execution logs.
- Existing maps, continuity calculations, financial scenarios, approvals, workflows and exports remain reachable and functional.
- The virtual office remains branded, responsive and linked to genuine execution.
- No new paid calls, limit resets, external actions or deployments occur without existing or explicit authorization.

Provide updated screenshots, a feature-to-navigation mapping, a list of backend changes, actual test results and remaining gaps. Update agents/STATUS.md. Preserve working user changes and document the rollout/rollback approach before publishing. Prioritize the investigation → answer questions → resume → findings flow before polishing secondary screens.
