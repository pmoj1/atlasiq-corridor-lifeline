# Cloud backend and macOS client deployment audit

Inspected 12 December 2026, Australia/Perth. The founder selected a cloud backend so monitoring can continue while the Mac is off. This document records the existing code and deployment gaps before the new desktop/cloud packaging changes. The subsequently implemented cloud runtime and explicit policy are documented in [the Render package](../deploy/render/README.md); the source observations below remain a baseline comparison. Neither document establishes an active cloud deployment.

## What GitHub can host

Keep source, build workflows, container build definitions, release notes and the DMG download in the GitHub repository and Releases. GitHub Pages serves static HTML, CSS and JavaScript; it does not run this Python HTTP service, SQLite ledger, background collectors or agent workers. See [GitHub Pages documentation](https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages).

The DMG should install a native client that connects to the deployed HTTPS AtlasIQ application. Closing that client must not terminate the cloud backend. Do not bundle a server access token, OpenAI key, customer records or an operational database in the DMG. An installable desktop window is not evidence that the backend is hosted.

## Existing source evidence

| Component | Inspected behavior | Cloud implication |
| --- | --- | --- |
| [Mining image](../deploy/mining-demo/Dockerfile) | Non-root Python image, port 8080, public process health check; command starts `mining_server` without `--monitor` | The current image does not automatically start the external source monitors |
| [Mining Compose](../deploy/mining-demo/compose.yaml) | `/data` persistent named volume, loopback host publication, read-only root, bounded logging/resources | Requires an independently configured HTTPS proxy and one stateful instance |
| [HTTP entrypoint](../corridor_lifeline/mining_server.py) | Starts Chief, live-agent scheduler and Chief post-run observer; `--monitor` separately starts point-weather, global, hazard, transport and news services | Worker existence is distinct from collection and paid-model enablement |
| [Live agents](../corridor_lifeline/mining_live_agents.py) | Initializes disabled on every process start; reloads the saved daily cap; records interrupted/indeterminate previous attempts | A restart currently pauses paid monitoring even when the previous process was enabled |
| [Workflow worker](../corridor_lifeline/workflow_worker.py) | Independent deterministic scheduler with a filesystem singleton lock, persistent execution leases and heartbeat | Must run beside the HTTP process against the same trusted local data directory |
| [Worker Compose](../deploy/workflows/compose.yaml) | Uses an explicitly selected external volume and no model credentials | The selected volume must be the API's actual data volume on the same host |
| [Private credentials](../corridor_lifeline/mining_credentials.py) | Environment credentials take precedence; local setup writes outside the repo; cloud setup panel is refused | Configure model credentials through the cloud secret manager |

No container build, persistent-volume restore or remote deployment was performed by this audit. The existing 256 MB container memory limit is an unverified candidate, not a measured capacity recommendation.

## Smallest compatible always-on topology

Use one always-on host with a durable local disk. Run one AtlasIQ HTTP service and one workflow CLI scheduler on that host, sharing the same `/data` directory. A single-host Compose deployment can share the named volume; a managed platform can instead use a reviewed process supervisor within one stateful service. The supervisor must propagate termination and fail visibly if a required worker exits.

Keep one HTTP process. LiveAgents uses an in-process single-flight and quota authority; multiple independent API processes must not be presented as an atomic distributed model budget. Do not enable autoscaling or multiple replicas against the same SQLite ledger. Do not place SQLite on a shared network filesystem. A later PostgreSQL/queue migration requires separate implementation and tests.

Persist the complete AtlasIQ data directory, including `mining.sqlite3`, source caches and workflow state. Cloud deployment must start with a new isolated directory or an explicitly approved, verified backup migration. Do not silently upload the founder's Mac database. Keep model credentials outside this volume.

A provider-generated HTTPS hostname can be used first, without editing the corporate domain's DNS. Set `ATLASIQ_PUBLIC_ORIGIN` to that exact origin and `ATLASIQ_ACCESS_TOKEN` to a random secret of at least 32 characters. The reverse proxy must retain the public Host header. Restrict direct backend access so the proxy cannot be bypassed.

## Startup policy that still needs to be made concrete

The existing local application deliberately pauses model automation after a restart. Preserve that behavior for local use. For the founder's always-on cloud request, introduce an explicit deployment policy that starts permitted source collectors, the Chief services and the workflow scheduler and re-enables model analysis within the saved daily allowance. This must be a clear cloud configuration choice, not a hidden inference from an API key being present.

Re-enabling must never delete history, reset today's attempt count, replay an indeterminate request or raise the saved cap silently. A newly provisioned ledger currently defaults to four attempts/day; the established local eight-attempt policy requires explicit cloud configuration. Missing keys, stale sources and exhausted allowances must remain visible. An enabled scheduler waiting for changed evidence is not an actively reasoning model.

The current HTTP main catches KeyboardInterrupt but does not install a graceful SIGTERM shutdown handler. The cloud entrypoint should close the listener, stop services and the workflow scheduler and retain indeterminate outcomes on termination. Test a normal restart and a forced termination separately.

## Desktop authentication contract

Reuse the existing gateway session flow. The page shell supplies a per-process CSRF token. `POST /api/login` requires that token, the exact origin and the operator-supplied access token. A successful response issues an HttpOnly, SameSite Strict session cookie; the configured HTTPS origin adds Secure. Sessions expire after eight hours and process restart clears them.

The native client can show the existing sign-in flow in its web view. If it adds a native login form, transfer the successful cookie to the web view's cookie store before opening `/office/`. Keep the access token out of URLs, logs, release files and repository settings. Do not expose a privileged JavaScript bridge to arbitrary remote pages. A configurable server address must require HTTPS for cloud operation and must not silently substitute localhost or a static demo.

The existing shared-token gate is suitable for a controlled demonstration. It is not individual account identity, role-based authorization, tenant isolation or a customer production security sign-off.

## Hosting choice and unresolved prerequisites

Choose an approved account and an always-on service with persistent local storage. A provider's free static tier does not satisfy the workload. For example, [Render's free-service documentation](https://render.com/docs/free) states that free web services sleep after 15 minutes without inbound traffic and cannot attach persistent disks. [Render persistent disks](https://render.com/docs/disks) require a paid service. These are capability checks, not approval to open an account or incur a charge.

An approved provider/account, region, recurring budget and deployment credentials are still needed. Model usage has separate costs and limits. Exact `atlasiqco.com` subdomain and authenticated domain control are required before DNS changes; neither public resolution nor a visible page proves ownership. Existing corporate website and mail records must remain untouched.

## Required release evidence

1. Build and run the actual container from the reviewed GitHub revision. Test authenticated UI/API access and the native client's HTTPS connection.
2. Confirm every intended source monitor, the Chief worker/observer and the workflow scheduler actually run. Inspect source timestamps and failures; `/api/health` alone proves only an answering HTTP process.
3. Verify the intended model cap and explicit enablement without making an unapproved paid call. Any approved live test must retain actual receipts and failed outcomes.
4. Restart the service and prove that saved assessments, source provenance, Chief events, workflow runs and daily counts survive. Confirm the intended cloud model restart policy and graceful worker shutdown.
5. Create an encrypted backup and restore it into an isolated volume; then recheck integrity and the application. A completed snapshot is not a tested restore.
6. Verify HTTPS, Host checks, cookie flags, CSRF, bounded/redacted logs and no secret in the DMG or container layers. Confirm source data permissions before commercial use.
7. Test with the Mac app closed and the Mac unavailable. Only the cloud host's independent recorded activity can establish Mac-off operation.

Until those checks succeed, describe the DMG as a packaged cloud client and deployment configuration as prepared. Do not label a download, successful CI build or process health response as a working hosted intelligence platform.
