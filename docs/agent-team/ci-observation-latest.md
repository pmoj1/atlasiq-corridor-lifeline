# CI observation — latest (A188, post-A175/A185 heads)

**Snapshot:** 2026-12-20 18:24:42Z UTC (2026-12-21 02:24 AWST), repo `pmoj1/atlasiq-corridor-lifeline`, `origin/main` snapshot `a7ac5d18f3d2fc46f7117e8a0721a413363081aa`.

**Scope/method:** evidence-only read-only GitHub API/CLI inspection (`gh api` per-head `actions/runs?head_sha=...`); no code/test/workflow/frontend/UI changes, no tokens/secrets printed, no email/buyer contact, no deployment/DNS/secrets/spend/signups/provider calls/package installs. All observed runs are workflow **`AtlasIQ controlled demo checks`** (id `447955187`, `.github/workflows/atlas-demo.yml`), job `verify`.

**Coverage audit before editing:** prior A185/A188 claim-base coverage in this file (`docs/agent-team/ci-observation-latest.md:1-36` at `99190c1`) recorded snapshot `14:04:42Z` at `origin/main` `b466f512…` (`:3`), covering `18c028b^..origin/main`: 14 commits / 13 runs = 9 completed success + 0 failures + 4 in_progress (`:11-14`), with `:36` counts/limits. **Uncovered gap proven:** heads after `0a704ce` up to current `origin/main` and their runs/statuses were not observed there. This A188 refresh updates only this doc + `AGENT-COMMS.md` + TASK-BOARD row 190 (evidence-only; existing coverage already proves the method, no test gap requiring new production code).

## Answer at snapshot

- Window **after `0a704ce` up to `origin/main` `a7ac5d18…`**: **17 commits / 17 runs = 15 completed (`success` 15, `failure` 0), 2 `in_progress`, 0 `queued`**.
- **All observed completed post-A175/A185 heads after `0a704ce` pass: 15/15 completed `success`, 0 completed failures, 0 failing test names; no controlled-demo failure observed in this window.** The exact-60s boundary test did not fail in any observed completed run.
- **In-progress at snapshot (NOT claimed green):** `50662585436` head `e28e974877e2147599ca38591d690ce7ae8589ac` and `50662690175` head `a7ac5d18f3d2fc46f7117e8a0721a413363081aa`.
- **Honest limits:** read-only snapshot at the stated time; later commits/runs after `18:24:42Z` unobserved; in-progress runs are not counted pass/fail or claimed green; no permanent-proof claim. No genuine workflow/test defect proven in this window; no fix performed or proposed here (record any future failing run ID/head SHA/job/step/test for a follow-up lane).
- **Pilot gate:** observed completed runs are green for the listed runs only; founder gates remain open/not done (buyer approval, deployment/DNS/TLS/secrets, pricing/commercial terms, retention/offboarding, Codex frontend/final UI acceptance and other founder gates), so overall verdict remains **NOT YET READY FOR PILOTS**.

## Exact runs for heads after `0a704ce` (up to snapshot `a7ac5d18…`)

| Head (full SHA) | Run ID | Status / conclusion | Created → updated (UTC) |
|---|---|---|---|
| `485dc5f0e16f7eba8f36d8fff2106f1fd6781f9c` | `50635982632` | completed **success** | 14:14:09Z → 14:18:26Z |
| `3781421abf30710710e63e9008db6c4dd2617f8c` | `50636153336` | completed **success** | 14:15:43Z → 14:20:02Z |
| `c5dc4bb125c79a8279e78f6cb6374df2291318b5` | `50636592951` | completed **success** | 14:19:54Z → 14:24:12Z |
| `240309bc19284e1eed701da19613c74888f80891` | `50637298125` | completed **success** | 14:26:30Z → 14:30:44Z |
| `56eb62851b309e0738246da30db7989a05de1a41` | `50637420641` | completed **success** | 14:27:39Z → 14:32:07Z |
| `67672ab6b58de01741f4fe39ef0a7252f217a3ea` | `50661465014` | completed **success** | 18:11:59Z → 18:16:37Z |
| `0c71fcd9235f1d67452d5745ff07703dd6c1da76` | `50661473273` | completed **success** | 18:12:04Z → 18:16:01Z |
| `99190c1b5dc49eafbe92b4a5ceed164e23aed0a3` | `50661517069` | completed **success** | 18:12:28Z → 18:17:10Z |
| `5117b5fef741059cf575b43ba0dd593215f4ce05` | `50661553501` | completed **success** | 18:12:48Z → 18:17:16Z |
| `54cae8593a064bc5cf039889ddd17e56001905f9` | `50661581430` | completed **success** | 18:13:03Z → 18:18:18Z |
| `2fd2608ab5e30f3e371045f7cb5bd591679fbb76` | `50661604852` | completed **success** | 18:13:15Z → 18:17:42Z |
| `46fd9c0b394b70c54703805da796e591d593b2b4` | `50661643138` | completed **success** | 18:13:39Z → 18:18:14Z |
| `135b56348e24d8514c61a3141b37daf14d6db6cc` | `50661845574` | completed **success** | 18:15:25Z → 18:20:00Z |
| `0bcd079a3e84e6d393a018f2d89422d9960ad8cc` | `50662016022` | completed **success** | 18:16:55Z → 18:21:41Z |
| `9463d6bf48835b917f2260ac893b757de8ee8e8b` | `50662342084` | completed **success** | 18:20:00Z → 18:24:22Z |
| `e28e974877e2147599ca38591d690ce7ae8589ac` | `50662585436` | **in_progress** — NOT claimed green | 18:22:09Z → 18:22:16Z |
| `a7ac5d18f3d2fc46f7117e8a0721a413363081aa` | `50662690175` | **in_progress** — NOT claimed green | 18:23:08Z → 18:23:16Z |

**Counts:** 15 completed success + 0 completed failure + 2 in_progress + 0 queued = 17 runs across 17 heads. **Failing test names:** none observed in completed post-A175/A185 window. **Follow-up:** none proven in this window; no workflow/test fix in this lane. **Local verification by A188:** focused `tests.test_pilot_read_rate_limit_honesty` Ran 3 tests in 1.594s OK; related rate-limit 10-module set Ran 72 tests in 41.303s OK; full Python suite foreground Ran 1010 tests in 225.311s OK (Python 3.12.16, Node v24.24.0, snapshot `99190c1`); `git diff --check` clean.
