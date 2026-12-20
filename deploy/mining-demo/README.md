# Mining demonstration deployment package

This package runs the isolated mining demo, preserving the existing local dashboard. It is a local/portable deployment definition: it does not itself provision cloud resources, deploy the weather desk, install scheduled collectors, publish a website or change DNS. A separate paid Render service (`atlasiq-cloud`) is live and documented in [deploy/render/README.md](../render/README.md); container execution of this local package is unverified on this Mac because Docker is unavailable.

## Run locally before a cloud release

From the project root, run `python3 -m corridor_lifeline.mining_server --host 127.0.0.1 --port 8080` with the project's available Python. Review the root README for the bundled Mac interpreter. Open the address printed by the server and complete the synthetic workflow. Use no customer data during this demonstration.

## Container preparation

Use a host with Docker and Compose already installed. Set `ATLASIQ_ACCESS_TOKEN` to a randomly generated secret of at least 32 characters using the host's secret manager or environment. Never commit it. Set `ATLASIQ_PUBLIC_ORIGIN` to the exact confirmed HTTPS origin, such as `https://demo.example.com`, without a trailing path. Configure the reverse proxy to preserve that Host header. `OPENAI_API_KEY` and `OPENAI_MODEL` are optional and both required to enable AI. Use a model supported by your account with Responses API function calling. Assessment AI is explicitly requested through investigation controls. Live-feed Sentinel/Auditor automation has a separate enable/pause control and a durable daily attempt cap; each attempt makes at most four model requests, and failures count. Real model runs have been verified locally (see the root README); this does not establish access in a new deployment. The native `/office/` command centre is included in the copied static assets and uses the same authenticated, cached telemetry API. No upstream Claude-Office server, hooks or terminal controls are required.

Run from this directory:

```sh
docker compose config --quiet
docker compose build
docker compose up -d
docker compose ps
docker compose logs --tail 50
```

The Dockerfile-specific `Dockerfile.dockerignore` limits accidental inclusion of generated caches and secrets. The Dockerfile copies `corridor_lifeline/` plus the schematic `config/locations.json` needed by the reused USGS parser. Review those paths before building and inspect the resulting image for unintended data. The Dockerfile pins `python:3.12-slim` to the registry-verified OCI index digest `sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14` (A46, 20 Dec 2026; see [A46 evidence](../../docs/agent-team/a46-dependency-vulnerability-scan.md)). This improves reproducibility but is not a Docker build/run verification, container vulnerability scan or approved release.

The service publishes port 8080 on the host's loopback interface. It refuses unauthenticated nonloopback service according to its application access-token checks. Place an independently configured HTTPS reverse proxy with authenticated access in front of it; retain firewall restrictions so clients cannot bypass the proxy. Do not expose the original dashboard on the public Internet. Verify unauthenticated requests fail, cookies and headers do not leak credentials, authenticated use succeeds, and the browser remains same-origin before publishing. A shared token is suitable only for a controlled demonstration; individual identities, authorization, revocation, abuse protection and a security review are needed for customer use.

## Persistence, health and recovery

`ATLASIQ_DATA_DIR=/data` is backed by the `mining-data` named volume. Keep one writer instance. Back up the volume using the hosting provider's approved encrypted volume snapshot/export process before an upgrade. Confirm a restore on an isolated test volume; snapshot creation alone does not verify recovery. Retain no operational secrets or API keys in the data volume. Approval records are review records, not purchase orders or dispatch instructions.

The container checks `/api/health` every 30 seconds. Check both the health endpoint and the authenticated end-to-end workflow; a healthy process does not establish upstream data freshness. The page shell and health check are public; assessment APIs require a signed-in demo session when a token is configured. Sessions expire after eight hours and restart clears them. Cookies are HttpOnly and SameSite Strict; HTTPS origins add Secure. POST requests require the same Origin and a per-process CSRF header. Shared-token login and costly refresh/AI actions have basic per-minute global limits. The Python server is a controlled-demo foundation, not a production multi-tenant gateway. Request logs are suppressed to avoid credentials and query data. Configure proxy access logs with redaction and bounded retention. Source collectors have separate explicit monitoring controls. Check their actual state and freshness after every release; process health does not establish collection success.

AI integration follows the [Responses API reference](https://developers.openai.com/api/reference/resources/responses/methods/create), with `store: false`, fixed read-only tools and sanitized failures. API responses and tool contracts have offline tests, and real local Sentinel/Auditor completions are recorded in the latest verification report. Live account/model access in a new cloud deployment remains unverified. The model sees the stored synthetic assessment and source records. Do not enter customer data without an approved data-handling arrangement.

For rollback, keep the previous reviewed image by immutable digest and its corresponding data backup. Stop the service, restore that image and a compatible data snapshot if the storage format changed, then repeat the health and workflow checks. Do not use `docker compose down -v` unless intentional data deletion is authorized.

## Release blockers

- Founder selected a subdomain of `atlasiqco.com`. Exact subdomain (proposed `demo.atlasiqco.com`) and authenticated ownership/control still need verification before any DNS change.
- Authenticated evidence of control of the registrar/DNS and current web-host account. DNS resolution and a visible browser tab do not prove ownership.
- Approved hosting account, region, recurring budget and API budget; none purchased here.
- Container build/run verification, HTTPS proxy setup, access control checks, backup/restore rehearsal and final application review.
- Source permissions for commercial use. Existing BOM RSS and free Open-Meteo evaluation feeds have restrictions; do not expose existing collectors as a commercial service without suitable rights.

After those checks, prepare the exact provider-generated DNS record and the chosen subdomain for founder review. Preserve the corporate website and all existing mail records. No DNS edit is authorized by this package.
