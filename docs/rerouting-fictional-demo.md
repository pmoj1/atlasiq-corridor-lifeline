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
