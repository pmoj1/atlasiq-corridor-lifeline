# CI observation — latest (A210, heads after `2840f80`)

**Snapshot:** 2026-12-21 00:40:07Z UTC (08:40 AWST), repo `pmoj1/atlasiq-corridor-lifeline`, `origin/main` snapshot `941893a0220bd58850af6872cc23c4a75d80e282`.

**Scope/method:** evidence-only read-only GitHub API/CLI inspection (`gh api` per-head `actions/runs?head_sha=...`); no production code, tests, workflows, frontend/UI or other lanes' files/rows changed; no tokens/secrets printed; no email sending/buyer contact, deployment/DNS/secrets/spend/signups/provider calls/package installs. GitHub API was accessible from this environment. All observed runs are workflow **`AtlasIQ controlled demo checks`** (id `447955187`, `.github/workflows/atlas-demo.yml`).

## Answer at snapshot

- Window **heads after `2840f80` up to `origin/main` `941893a`**: **12 commits / 12 runs = 11 completed (`success` 11, `failure` 0), 1 `in_progress`, 0 `queued`, 0 no-run**.
- **Per-head status is recorded exactly in the table below:** every completed run is `success`; run `50701911473` on head `941893a0220bd58850af6872cc23c4a75d80e282` is **`in_progress` and is NOT claimed green**.
- **Completed failures:** 0. **Failing test names:** none observed. No workflow/test defect proven; no fix performed/proposed here.
- **In-progress at snapshot (pending, NOT pass/fail):** `941893a0220bd58850af6872cc23c4a75d80e282` — run `50701911473` — `in_progress`, created `00:36:08Z`, updated `00:36:18Z`.
- **Limits:** read-only snapshot at stated time; later commits/runs after `00:40:07Z` unobserved; pending run not counted pass/fail or claimed green; no CI-green claim beyond the listed completed runs.
- **Verified baseline:** Tendai suite **1021 OK skipped=1 at `00b1667`**, with code tree unchanged since; A210 is docs-only/evidence-only and did not re-run a suite. Founder gates remain open/not done; overall pilot gate stays **NOT YET READY FOR PILOTS**.

## Exact per-head runs (after `2840f80` up to snapshot `941893a`)

| Head (full SHA) | Run ID | Status / conclusion | Created → updated (UTC) |
|---|---|---|---|
| `14fab8fa2f2dc4d4ab861b43eca6c11a92c2906e` | `50701017467` | completed **success** | 00:28:10Z → 00:32:58Z |
| `4fbb2068eaba248cefc43935932a5991ca16a7e3` | `50701322142` | completed **success** | 00:30:49Z → 00:35:13Z |
| `c9011500d5bf5c321abe2c86bad4cd7e584e7c4e` | `50701367518` | completed **success** | 00:31:15Z → 00:36:05Z |
| `a0a23740de710753bc989ae4ce954094e1ff1de7` | `50701414893` | completed **success** | 00:31:43Z → 00:36:37Z |
| `3e6ccee92577f8f59ae58472340aa0569fd4d3d3` | `50701474545` | completed **success** | 00:32:14Z → 00:36:36Z |
| `c6294bd26d0a16bb490f5dadfe1388efd1a6143c` | `50701564127` | completed **success** | 00:33:03Z → 00:37:37Z |
| `e39956b1f0e0426afe1b76beb4fe071c7c279c76` | `50701662245` | completed **success** | 00:33:57Z → 00:38:32Z |
| `39d888622fab51d34b9ba4627cb43e51c7d5a9f8` | `50701784451` | completed **success** | 00:35:04Z → 00:39:44Z |
| `13ea0e282ebd9e0b5a450b57c897a2feb67f4c32` | `50701796656` | completed **success** | 00:35:10Z → 00:39:42Z |
| `c38cfdd2db4f3fc41f36d9138f3bb00c26524dcc` | `50701848894` | completed **success** | 00:35:36Z → 00:40:05Z |
| `54fec97972429f3dc09d540e88e19bbe58915a85` | `50701870616` | completed **success** | 00:35:47Z → 00:40:02Z |
| `941893a0220bd58850af6872cc23c4a75d80e282` | `50701911473` | **in_progress** — NOT claimed green | 00:36:08Z → 00:36:18Z |

**Counts:** 11 completed success + 0 completed failure + 1 in_progress + 0 queued = 12 runs across 12 heads. **Failing test names in completed window:** none. **Follow-up:** none proven; if a later run fails, record exact run ID/head SHA/job/step/failing test name for a follow-up lane. **Local verification:** A210 is docs/evidence-only (0 code/test/workflow/frontend/UI files changed), so no new full Python suite was run; verified baseline is Tendai suite **1021 OK skipped=1 at `00b1667` with code tree unchanged since**; `git diff --check` clean.
