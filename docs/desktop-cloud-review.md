# Independent review: macOS cloud client and cloud runtime

Reviewed 12 December 2026, Australia/Perth. This review covers the native Swift client, DMG build script/release workflow, and prepared single-instance Render runtime. It does not establish a deployed cloud service, successful remote login, Apple notarization or operation while the Mac is off.

## Result

The inspected implementation is suitable for publishing a clearly labelled development preview and a reviewable deployment package. No remaining release-blocking source defect was identified after the origin-validation fixes below. Cloud creation and recurring charges require the founder's approval. Actual hosted execution, persistent-disk restart/restore and authenticated desktop-to-cloud access must be verified after provisioning.

The DMG installs a native HTTPS client. It neither embeds the Python backend nor downloads and executes repository code. The backend continues independently only when a suitable cloud service is actually running. GitHub holds source, build workflows and release downloads; GitHub Pages cannot run this Python/SQLite/background-monitoring workload.

## Checks performed

- Compiled the actual native client for `arm64-apple-macos13.0` using Apple's Swift compiler, AppKit and WebKit. Its **33 built-in assertions passed**, and `--version` returned **0.3.0**. `plutil -lint desktop/macos/Info.plist` passed.
- Independently compiled the actual origin parser without launching AppKit. HTTPS normalization, default port handling, credential/query/fragment/path rejection, local/short/octal/hex IP rejection and off-origin navigation denial passed. This permanent regression is in `tests/test_desktop_release.py`.
- `hdiutil verify dist/macos/AtlasIQ-0.3.0-macOS-arm64.dmg` passed. Strict code-signature verification of the staged app passed. Inspection confirmed an **ad-hoc signature with no Team Identifier**, not a Developer ID or notarized distribution.
- Inspected the actual staged app: executable, Info.plist, icon, Build.json and signature resources only. No backend code, operational database, Python environment, access token or OpenAI key was bundled.
- Independently ran **13 cloud-runtime tests successfully**, using injected services and temporary storage. They cover malformed configuration, default no-paid-autostart, explicit enablement, singleton ownership, restricted root initialization, symlink denial, cooperative SIGTERM, source/Chief/workflow startup, closure and unexpected worker failure.
- Independently ran the two permanent desktop/restart review tests successfully. The SQLite test retained completed, failed and indeterminate attempts across a manager restart and explicit re-enablement without resetting the count or making a provider request.
- Reviewed persistent WebKit cookies, ordinary root-page sign-in, same-origin HTTPS navigation, external user-link handling, default TLS validation, denied camera/microphone capture and absence of a privileged JavaScript bridge. The public health response is a compatibility check, not individual identity or authentication proof.
- Reviewed the GitHub workflow's architecture-specific builds, packaged self-tests, image verification/checksums, preview wording and release publishing only on an explicit desktop tag. No workflow run or GitHub publication was performed by this reviewer.

## Findings addressed

The initial cloud configuration accepted malformed DNS hostnames. The owner tightened host syntax and added rejection cases. A separate review found that accepting mixed-case hostnames and explicit default HTTPS ports without normalization would fail the gateway's exact Host comparison when the native client normalized the same origin. The owner now canonicalizes these inputs, with a regression for `https://Example.COM:443/` to `https://example.com`.

The build's optional Developer ID path originally retained unconditional ad-hoc wording in its included README. That wording was corrected by the lead. The default preview remains honestly labelled ad-hoc and not notarized.

## Deployment and distribution gates

1. Approve the cloud provider and recurring budget before service or disk creation. The prepared paid single-instance/persistent-disk configuration does not itself establish a purchase or running service.
2. Enter cloud model credentials through the host's secret manager. Never place them in source, the DMG or a URL. Automatic model startup defaults off; enabling its explicit deployment policy preserves durable attempt counts. A fresh paused service retains the existing manager's default cap until an operator saves a cap; the cloud cap environment variable applies to explicit automatic enablement.
3. Build and run the real container, verify HTTPS and normal authenticated web/desktop access, inspect source monitor and worker health, and test persistent data through a restart. The reviewed offline tests do not exercise Docker or the provider's volume ownership.
4. Verify cloud execution independently while the Mac app is closed. A static health response or a DMG download is insufficient evidence.
5. Obtain a Developer ID signing identity and Apple notarization for normal trusted public installation. Do not disable Gatekeeper or certificate checks to compensate for a development signature.
6. Retain the controlled-demo security boundary: one HTTP/model service and one workflow scheduler on the same local persistent filesystem, with no horizontal SQLite scaling. This increment does not provide tenant isolation, enterprise identities, PostGIS or full production readiness.

The reviewer made no provider calls, source refreshes, purchases, DNS edits or deployment mutations. Only the two review-owned files were added: this report and `tests/test_desktop_release.py`.
