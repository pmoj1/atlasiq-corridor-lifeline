# Claims lane continuation — 18 December 2026

## Outcome and scope

Created `docs/pilot-claims-register.md`: supported/assumed/blocked claims for runway calculations, HTTP tenant auth, synthetic/live provenance, savings/prediction, commercial data rights, backup/security and privacy/terms. Includes honest pilot copy and requirements for professional agreement/privacy review, not legal certification.

Read `AGENTS.md`, README, `agents/STATUS.md`, `agents/roles/data.md`, `AGENT-COMMS.md`, `TASK-BOARD.md`, the pilot offer/readiness plan, pilot UI/API wiring notes, relevant source and source-rights/historical evidence. Current assignment overrides coordination instructions to pull/push/update shared files: this specialist made no shared coordination edits, commits, pushes or additional agents.

## Top commercial blockers

1. **Integrated data boundary acceptance:** pilot HTTP source now exists locally, while earlier board/UI notes say unwired and API verification is pending. Lead must report final integrated HTTP tenant/auth/security tests and connected pilot UI evidence. Do not infer deployment from source.
2. **Commercial source permissions:** open/free endpoints are not blanket commercial grants. Resolve or disable restricted sources, including Open-Meteo evaluation and provisional VicEmergency/BOM uses; record attribution, caching/export and redistribution rights.
3. **Recovery and security operations:** persistent storage and old local restore evidence do not establish scheduled, off-host pilot backups or current production recovery. Integrate the backup/security lanes' exact findings without upgrading synthetic drills into production readiness.
4. **Agreement/data handling:** pricing, accuracy targets and reference rights are proposals. Unconditional confidentiality/deletion claims exceed the evidence; settle processors/residency, retention, backup exceptions, incident handling, secure intake and offboarding. Get appropriate legal review.
5. **Public HTTPS and policy verification:** root-domain TLS hostname validation failed here. No current website claims or terms/privacy presence/absence could be verified.

## Website observation limits

`webfetch` GET failed with a transport error. Read-only follow-up:

```sh
curl --head --location --max-time 30 --proto '=https' --proto-redir '=https' https://atlasiqco.com
```

Actual result: exit 60, certificate subject name does not match `atlasiqco.com`. No bypass, downgrade, form submission, sending, spending or deployment. The prior task-board “honest/no terms/privacy visible” observation remains historical and was not independently reproduced. Local website drafts/snapshots do not establish current public deployment.

## Verification

Documentation-only lane: no product suite, runtime smoke test or paid model run. Historical test counts referenced by other documents were not rerun or adopted as new results.

- `git diff --check -- docs/pilot-claims-register.md docs/agent-team/claims-continuation.md` → exit 0, no output. These new files are untracked until lead integration, so this alone is not a content check.
- `python3 - <<'PY'` with a read-only `pathlib`/`re` checker over exactly these two files → exit 0: `Checked 2 owned documents and 20 repository path anchors; 0 errors`. The checker checked backtick-delimited repository file paths, relative Markdown link targets if present, and trailing whitespace. There are no relative Markdown hyperlinks in these drafts; primary URLs were not availability-tested except the failed website probe above.
- Source symbol check: `calculate_continuity` exists in `corridor_lifeline/mining.py`; the reading calculation and HTTP handlers were read directly. These are consistency checks, not executable correctness/security tests.

## Handoff

Lead owns integration and coordination. Reconcile dated “unwired” notes with final HTTP implementation, append actual acceptance evidence, incorporate security/backup results and decide which gates block first real data. Review offer amendments before external use; do not imply founder acceptance of proposed terms. Only the two assigned new documents were edited by this lane.

---

# Wave 2 continuation — 18 December 2026 (lane W2-D)

Read-only claims/rights follow-up only. No product code, no customer data, no sending, spending, deployment, commits or pushes. Files owned and changed: `docs/agent-team/provider-rights-register.md` (new) and this Wave 2 append to `docs/agent-team/claims-continuation.md`. Nothing above this line was rewritten; earlier statements remain dated historical records.

## Outcome

- Created `docs/agent-team/provider-rights-register.md`: deployment-specific rights evidence for every enabled dependency — USGS, GDACS, NASA EONET, Open-Meteo, Main Roads WA, ADSB.lol, GDELT, OpenFreeMap/OpenMapTiles/OpenStreetMap, VicEmergency (active fetch, conditional display), OpenAI model path, vendored code/fonts/artwork/Natural Earth, and the preserved legacy desk (BOM, JMA Himawari, ARTC). Each row records what is fetched/displayed, access mode, attribution actually rendered, cached terms version/date where known, caching/export/redistribution implication, commercial status, repo anchor/official URL, unfilled approver placeholder and required action before a paid pilot.
- No provider permission was granted or assumed. Only permissive vendored notices already in the repository (MIT/OFL/BSD/Apache/ISC/0BSD, Natural Earth public domain) are recorded as **Cleared** subject to retaining notices and founder sign-off. Everything external is **Needs review** or **Blocked**.

### Rights status at a glance

| Status | Dependencies |
|---|---|
| **Blocked** | Open-Meteo (free endpoint recorded as evaluation/non-commercial; no commercial licence configured); VicEmergency (terms restrict reproduction/commercial use; fetch remains active even when display excluded); BOM warnings if legacy desk enabled (recorded personal/non-commercial) |
| **Needs review** | USGS; GDACS (Mar 2025 terms saved, not interpreted); NASA EONET; Main Roads WA (CC BY 4.0 credit shown, not approved); ADSB.lol (ODbL 1.0 export/share-alike unresolved); GDELT; OpenFreeMap/OpenMapTiles/OSM (display permissive per 10 Dec repo record, export/offline unresolved); OpenAI model path; JMA Himawari and ARTC news (legacy desk); website photography |
| **Cleared (notices retained; founder sign-off still required)** | Claude-Office MIT adaptation, Space Grotesk OFL 1.1, MapLibre BSD-3, deck.gl/luma/loaders/Turf/dependency licences, Natural Earth public-domain geometry |

### New cross-cutting rights findings

1. Collection in `mining_server.py` `--monitor` starts global, hazard, open-operations and news collectors unconditionally; there is no rights-derived per-provider enable switch. Documentation alone does not stop a fetch.
2. VicEmergency is fetched on every hazard refresh regardless of public-origin display filtering (`geospatial.py` excludes features from API output, `hazard_intelligence.py` still requests and caches them).
3. Persistent map attribution credits GDACS, NASA EONET, ADSB.lol ODbL, Main Roads WA CC BY, Natural Earth, OpenFreeMap/OpenMapTiles/OSM when loaded, and “Victoria warnings (local research)”. USGS, Open-Meteo and GDELT credit appears only in per-record fields/source URLs; adequacy is unverified.
4. Cached provider records can flow into cached API responses, briefings and report exports; no consolidated third-party credits block was found in exports.
5. Approver placeholders are unfilled across the register.

## Read-only website verification — 18 December 2026

Run from the repository directory with the system `curl` (LibreSSL 3.3.6). No `--insecure`, no plain-HTTP downgrade, no form submission, no credential entry, no deployment. These are observations from this environment at the recorded time, not a diagnosis of cause or a statement that certificates do or do not exist for every network path.

### Exact commands and actual results

| Command | Result |
|---|---|
| `curl -I -sS --max-time 20 --proto '=https' --proto-redir '=https' https://atlasiqco.com` | Exit **35**: `curl: (35) LibreSSL/3.3.6: error:1404B438:SSL routines:ST_CONNECT:tlsv1 alert internal error`. No HTTP status line or headers returned. |
| `openssl s_client -connect atlasiqco.com:443 -servername atlasiqco.com </dev/null` | Connection attempts TLS 1.3, server sends `SSL alert number 80` (internal error); **no peer certificate available**. |
| `curl -I -sS --max-time 20 --proto '=https' --proto-redir '=https' https://www.atlasiqco.com` | Exit **60**: `SSL: no alternative certificate subject name matches target host name 'www.atlasiqco.com'`. No HTTP status line or headers returned. |
| `openssl s_client -connect www.atlasiqco.com:443 -servername www.atlasiqco.com </dev/null \| openssl x509 -noout -subject -issuer -dates -text` | Subject `C=US, ST=California, L=San Francisco, O=Netlify, Inc, CN=*.netlify.app`; Issuer `DigiCert Global G2 TLS RSA SHA256 2020 CA1`; validity Not Before 16 Feb 2026, Not After 19 Mar 2027; SAN `DNS:*.netlify.app, DNS:netlify.app` (does not cover `www.atlasiqco.com`). |
| `dig +short atlasiqco.com A` | `99.83.190.102`, `75.2.60.5` (two A records; no AAAA returned). |
| `dig +short www.atlasiqco.com CNAME` / `A` | CNAME `darling-tartufo-ec408f.netlify.app.`; A `16.179.249.222`, `54.253.94.210`. |
| `dig +short atlasiqco.com NS` / `SOA` | `nsc1–nsc4.squarespacedns.com.`; SOA hostmaster `cloud-dns-hostmaster.google.com.` |
| `curl -I -sS --max-time 20 --proto '=https' https://darling-tartufo-ec408f.netlify.app` (resolved CNAME target of `www`) | HTTP/2 **200**, `server: Netlify`, `strict-transport-security: max-age=31536000; includeSubDomains; preload`, `link: <https://atlasiqco.com/>; rel="canonical"`. Cert for the Netlify target is also `*.netlify.app` (same issuer/validity). |
| `curl -sS --max-time 20 --proto '=https' https://darling-tartufo-ec408f.netlify.app/` (GET, read-only) | HTTP 200, 14052 bytes, `<title>AtlasIQ \| Corridor Lifeline</title>`. Content is a marketing page “Under development” for Corridor Lifeline with founder section, contact `mailto:admin@atlasiqco.com`, links to `/waitlist`, `/assets/photo-credits`, `css/style.css`, Space Grotesk font. Footer: “Consult official warnings and operator advice for operational decisions.” Minimal HTML differs from local `website/draft/index.html` (Netlify-injected HTML comment, clean URLs, quote style); not byte-identical to any checked local copy. |
| `curl` against that Netlify target for `/waitlist`, `/assets/photo-credits`, `/privacy`, `/terms`, `/terms-of-use`, `/legal` | `/waitlist` **200** (shows mailto `admin@atlasiqco.com`, explicitly no operational alerts/guaranteed pilot access); `/assets/photo-credits` **200** (Unsplash credits, “Images supplied for this project”, Natural Earth outline note); `/privacy` **404**, `/terms` **404**, `/terms-of-use` **404**, `/legal` **404**. These 404s were observed on the Netlify CNAME target only. |
| `curl -sS --max-time 20 --proto '=https' 'https://hstspreload.org/api/v2/status?domain=atlasiqco.com'` | HTTP 200 JSON: `{"name":"atlasiqco.com","status":"unknown","bulk":false,"preloadedDomain":""}` — not on the HSTS preload list. |

### What this establishes and what remains unverified

- **Established by observation:** `atlasiqco.com` and `www.atlasiqco.com` do not complete certificate-validated HTTPS requests from this host; apex fails the TLS handshake with an internal-error alert and no certificate, and `www` fails hostname validation because it is served a `*.netlify.app` certificate. DNS shows Netlify load-balancer addresses for the apex and a Netlify CNAME for `www`. The CNAME target itself serves the AtlasIQ Corridor Lifeline marketing page over a valid `*.netlify.app` certificate. No `privacy`, `terms`, `terms-of-use` or `legal` page was served at the tested paths on that target. The apex is not on the HSTS preload list.
- **Not verified:** HTTP response/redirect behaviour of `https://atlasiqco.com` or `https://www.atlasiqco.com` (none could be observed through certificate-validating clients); whether Netlify custom-domain configuration or certificates exist for the apex/www under another setup or from other networks; plain-HTTP (port 80) redirect behaviour (not tested, to avoid an HTTP downgrade); whether the Netlify CNAME target is formally the intended production origin or a preview; whether the custom domain will serve the same content once TLS is repaired; the presence/absence of privacy or terms pages on the custom domain itself; form/waitlist submission behaviour (mailto link only was inspected; no form was submitted); and any authenticated product behaviour (the `/pilot` portal, API, or `atlasiq-cloud.onrender.com` were not probed).
- **Contrast with the earlier entry:** the earlier claims-lane section recorded exit 60 “no alternative certificate subject name matches target host name 'atlasiqco.com'” for the apex. The fresh observation differs (apex exit 35 TLS internal error; exit 60 was seen on `www`). Treat the earlier result as that session's dated observation, not as the current one. No old “no terms/privacy visible” claim is restated as a current-atlasiqco.com observation.
- **Claims relevance:** the deployed marketing page currently on the Netlify CNAME target describes Corridor Lifeline as under development, presents the rule-score/prototype caveats and “under development” disclaimers, and does not assert measured savings, closure prediction, customer endorsements or live operational alerts. It has no privacy or terms link in the rendered footer/navigation inspected. That is a page-content observation on the Netlify target, not a verified status for `https://atlasiqco.com`.

## Top remaining commercial blockers (updated for Wave 2)

1. **Data rights are not cleared for a paid pilot.** Open-Meteo is blocked (no commercial licence); VicEmergency is blocked and still actively fetched; BOM warnings are blocked as-is if the legacy desk is on. USGS, GDACS, NASA EONET, Main Roads WA, ADSB.lol, GDELT, OpenFreeMap/OpenMapTiles, OpenAI processing terms and website photography are all **Needs review** with no approver. Add per-provider disable switches or recorded permissions before enabling a paid environment; record approver/date per row in `docs/agent-team/provider-rights-register.md`.
2. **Public custom-domain HTTPS is not functional under certificate validation.** Both `atlasiqco.com` and `www.atlasiqco.com` fail TLS validation from this host; only the underlying Netlify target serves the site. Fix/provision certified custom-domain hosting, then re-run read-only verification. Until then, any public “live at atlasiqco.com” or policy-presence claim is unverified.
3. **Policies and agreement still outstanding.** No privacy/terms page was served on the tested Netlify paths; commercial agreement, privacy notice, processor/residency, retention/deletion/backup exceptions, security acceptance and offboarding remain open per `docs/agent-team/CONTINUATION-ACCEPTANCE.md` and `docs/pilot-claims-register.md` (C10–C15). Photography and third-party export credits also need resolving.
4. **Integrated evidence and recovery gates carried forward.** Final integrated HTTP tenant/auth/security results, connected portal evidence, automated off-host backup/restore and production HTTPS configuration remain lead/other-lane responsibilities; this lane did not re-run product tests or inspect customer data.

## Verification performed (this lane)

- Documentation-only. No product tests, runtime smoke tests, provider calls, model calls, purchases or deployments were run.
- Local Markdown link/path check over `docs/agent-team/provider-rights-register.md` and `docs/agent-team/claims-continuation.md`: 0 relative markdown links; 70 backticked repo path occurrences resolved; no trailing-whitespace errors.
- Read-only DNS/TLS/HTTP probes listed above. Raw HTML fetched from the Netlify target was written only to `/tmp/atlasiq-site-index.html`; not added to the repository.

## Handoff

Lead owns integration, independent review, commits and publication. Before external use: replace approver placeholders with named/dated decisions, add provider disable switches or recorded permissions, repair custom-domain TLS and re-verify, and do not quote historical test counts or earlier TLS results as current. Only the two owned documentation files were touched by this lane.
