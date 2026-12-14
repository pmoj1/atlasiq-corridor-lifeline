# Fictional rerouting workflow

This prototype demonstrates the founder's proposed loop without issuing permits, contacting authorities or messaging drivers. All road conditions, routes, vehicles, permissions and messages in it are simulated. It is not evidence that a real road is passable or legally available.

Open **More → Rerouting demo** in the locally updated workspace, or `/reroute-demo` on the same server. The page uses the existing workspace gateway and shared navigation.

The demonstration follows a blocked route, alternative comparison, a draft access application, simulated review/approval and a mock driver notification. It should reject alternatives that do not meet the scenario's vehicle/load constraints. Changing an upstream choice must invalidate later approvals. Reset returns to the initial scenario.

No live source fetch, model call, permit submission, purchase or driver message is made by this prototype. It uses a deterministic fictional scenario; the production investigation/agent office does not gain a new live transport capability from this page.

For a real implementation, first identify the country and road manager, vehicle/load restrictions, approved operational process and source freshness requirements. Reliable alternatives and current access permissions must be checked. Authority approval, when needed, comes from that authority; an application or an internal planning decision is not an issued permit.

Local verification and limitations are recorded in `agents/STATUS.md`. Cloud publication is a separate step.

## Verified in this increment

The project interpreter passed all460backend tests. The independent reviewer passed the two new state-machine tests, five navigation checks and additional boundary probes. Browser testing exercised approval, refusal, blocked incompatible routes, mock notification, changed-load invalidation and reset. The corridor CLI demo and JavaScript syntax checks passed. Local preview: http://127.0.0.1:8795/reroute-demo. This preview uses temporary storage with no monitoring/model workers started. It remains a local prototype; cloud publication has not occurred.

## Publication preparation - 14 December 2026

Prepared for the existing GitHub repository and current Render app at the founder's request. Fresh [screenshots](screenshots/rerouting-demo/README.md) show the draft and mock-notification states. Deployment is verified separately after the exact code revision is published.

## Cloud deployment verified - 14 December 2026

Published code `2d80b8cc588360328b3097376f255b912773dba8`, exact tree `47660b91547e00925cf079368455c828bbac3337`. Existing Render deployment `dep-dcfoo3i9lscs739ltq50` reached live. Matching [GitHub checks](https://github.com/pmoj1/atlasiq-corridor-lifeline/actions/runs/49226970836) passed.

Open [the cloud rerouting demo](https://atlasiq-cloud.onrender.com/reroute-demo) after normal workspace sign-in, or use **More → Rerouting demo**. Actual deployed browser flow verified blockage, compatible detour, draft, simulated approval, mock notification, text-record download and reset. Static navigation/HTML/JS/CSS matched the exact published Git blob hashes. Anonymous page access returned401. [Cloud screenshot](screenshots/rerouting-demo/cloud-workflow.png).

No new hosting, DNS, secrets configuration, authority submissions or driver messages were introduced. Existing cloud monitoring continues under its existing configuration; this demo makes no model requests. The Mac cloud client reads the hosted app and requires no new DMG for this page. Reload/reconnect if its existing session was reset by deployment.
