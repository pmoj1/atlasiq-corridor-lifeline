# Frontend remediation evidence

Initial audit remains preserved at `0140d10`; product baseline was `284e17c`. Work occurred on `fix/ui-compliance-20261210`. Only assigned `mining.html`, `mining.css`, and `workspace.js` were changed by this assignment. Lead-owned calculator/API/formatter changes and original audit files were not edited.

## Corrected behavior

- **AUD06 — weather responsive containment:** Weather grid children now have `min-width:0` and a bounded width. The forecast table retains its complete 48-hour columns and its own horizontal scrolling region. Mobile station lists and toolbar/slider children shrink or scroll internally. No forecast controls or data were removed. Lead browser retesting must establish actual document width at all seven requested viewports.
- **AUD07 — saved layout representation:** Initial browser evidence established that Feed control showed `228` after a `320` preference was saved. It did **not** establish that the restored CSS geometry was also lost. The original CSS restoration existed; the new logic mirrors validated restored width values into the visible sliders, clamps to the legal control range, preserves width on perspective selection, and resets the displayed sliders when Reset layout clears geometry. Saved perspective applies only when the URL contains no explicit view/scope/entity context. Native resize heights with fractional pixels now survive validation and restoration.
- **AUD10 — semantic and legacy boundary fixes:** The interactive SVG fallback now uses `role=group`; the dependency graph already used that role and retains it. `workspace.js` field rows now use `dl` around `dt/dd`, with zero margin preserving the existing row layout. Main is programmatically focusable for the skip-link handler. The original Australia desk is explicitly labeled as a separate legacy service; its existing destination is preserved. Complete integration of the original desk remains unfinished.
- Added the lead's `/assets/formatters.js` reference before `mining.js`; monetary formatting itself is lead-owned. Metric values wrap without imposing a wider page.

## Checks actually run

1. `/Users/a111/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node --check corridor_lifeline/dashboard_assets/workspace.js` — exited 0 after final edits.
2. The same explicit Node runtime ran `artifacts/ui-audit/remediation/frontend/layout-source-check.cjs` — six controller cases passed, recorded in `layout-source-check.json`. It executes the actual current layout-controller source against a small DOM/storage adapter: stored widths/control reflection, explicit deep-link precedence, empty-URL saved perspective, edits/reload, fractional native height, and reset. This is a source-level behavioral check, not a browser/rendering test.
3. Static HTML/source assertions passed: unique IDs, focusable main, group roles, definition-list field rows, formatter script order and balanced CSS braces. See `static-checks.json`.
4. `git diff --check` passed for all three assigned product files.

An initial bare `node` probe stalled; it was inspected/stopped only within this assignment's own command session. All reported final Node checks use the explicit off-cloud runtime path above.

No browser/CUA control, external source refresh, paid model request, deployment, installation or DNS action was performed by this assignment. No broad UI-compliance, seven-size browser result, screen-reader or formal WCAG/AA PASS is claimed. Lead owns the actual browser recheck and full regression integration.

## Lead integration and final retest

After this specialist checkpoint, the lead added the bounded legacy readiness API and disabled links when no matching service runs. The first independent security review identified redirect/proxy risks; the final helper disables both. The original desk remains separate and unavailable at final handover. Actual lead browser checks subsequently covered all 56 requested view/viewport combinations with no page-level horizontal overflow, persisted width controls/deep-link context, skip/dialog keyboard behavior and planning/export. See the root compliance report and `remediation/browser/` for scope and evidence. Formal WCAG and browser profiling remain unverified.
