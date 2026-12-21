# CI observation — latest (A195, post-`610b31a` heads)

**Snapshot:** 2026-12-21 00:15:50Z UTC (08:15 AWST), repo `pmoj1/atlasiq-corridor-lifeline`, `origin/main` snapshot `4648159b2a98ccf774302a0d19a6aa34091b841e`.

**Scope/method:** evidence-only read-only GitHub API/CLI inspection (`gh api` per-head `actions/runs?head_sha=...`); no code/test/workflow/frontend/UI changes, no tokens/secrets printed, no email/buyer contact, no deployment/DNS/secrets/spend/signups/provider calls/package installs. All observed runs are workflow **`AtlasIQ controlled demo checks`** (id `447955187`, `.github/workflows/atlas-demo.yml`), job `verify`. Prior A185/A188 coverage in this file is superseded for this post-`610b31a` window; **new uncovered gap filled:** commits at/after `610b31a` up to current `origin/main` had not been observed here.

## Answer at snapshot

- Window **`610b31a^..origin/main` (`4648159`)**: **16 commits / 16 runs = 11 completed (`success` 11, `failure` 0), 5 `in_progress`, 0 `queued`**.
- **All 11 observed completed runs are `success`; 0 completed failures; 0 failing test names observed.**
- **In-progress at snapshot (NOT claimed green):** run `50699132896` head `d8664166a03f24a788626c0f80d2856bc095c966`; run `50699165809` head `e076e6374e71b9131c151721f6319081862db8c6`; run `50699212854` head `a8a52cb5d852f33662b5460920ebbdf1636ace83`; run `50699561004` head `8f7c43f7538de91c7ee55a5faf5a34aa8761d644`; run `50699627320` head `4648159b2a98ccf774302a0d19a6aa34091b841e`.
- **Honest limits:** read-only snapshot at stated time; later commits/runs after `00:15:50Z` unobserved; in-progress runs are not counted pass/fail or claimed green. GitHub API was accessible from this environment; no CI-green claim beyond the listed completed runs. No genuine workflow/test defect proven in this window; no fix performed/proposed here.
- **Pilot gate:** observed completed runs are green only for the listed runs; founder gates remain open/not done (buyer approval, deployment/DNS/TLS/secrets, pricing/commercial terms, retention/offboarding, Codex frontend/final UI acceptance and other founder gates), so overall verdict remains **NOT YET READY FOR PILOTS**.

## Exact runs in window (at/after `610b31a`)

| Head (full SHA) | Run ID | Status / conclusion | Created → updated (UTC) |
|---|---|---|---|
| `610b31a387c180d8df6c851ff394fea5e706a048` | `50663031574` | completed **success** | 18:26:12Z → 18:30:52Z |
| `a6e83f9635342c633c84b48ef3a5ee324eb71f39` | `50698290001` | completed **success** | 00:03:19Z → 00:07:54Z |
| `dce3d09488ccaf22296764d5472f6cef1eda3541` | `50698320613` | completed **success** | 00:03:38Z → 00:08:18Z |
| `2de5bc152cf5726a8c01eb054353e24d075760ec` | `50698349153` | completed **success** | 00:03:54Z → 00:08:34Z |
| `9bd1b8a74b32dacf180bf4abcdd893f0ebe76993` | `50698381593` | completed **success** | 00:04:13Z → 00:08:41Z |
| `61bb51f115332d707e3cb62a1d3cfec580504565` | `50698489134` | completed **success** | 00:05:13Z → 00:09:57Z |
| `fed3a96d4c9883558eac592e5e8340b3c6d5af60` | `50698748406` | completed **success** | 00:07:38Z → 00:12:01Z |
| `d9b6fb89baaf5ff6d4237d3f645a7e080a936783` | `50699006884` | completed **success** | 00:09:55Z → 00:14:21Z |
| `c590863aeeafd2c40e74aa0da1250076bb13893e` | `50699022878` | completed **success** | 00:10:04Z → 00:14:35Z |
| `92d19d9354077d4ae71809b7e4bb77834f39573d` | `50699079300` | completed **success** | 00:10:37Z → 00:15:31Z |
| `006e8e93dca045c2edbeeb2a1f88f13a8a3cab28` | `50699090946` | completed **success** | 00:10:42Z → 00:14:52Z |
| `d8664166a03f24a788626c0f80d2856bc095c966` | `50699132896` | **in_progress** — NOT claimed green | 00:11:03Z → 00:11:12Z |
| `e076e6374e71b9131c151721f6319081862db8c6` | `50699165809` | **in_progress** — NOT claimed green | 00:11:20Z → 00:11:27Z |
| `a8a52cb5d852f33662b5460920ebbdf1636ace83` | `50699212854` | **in_progress** — NOT claimed green | 00:11:45Z → 00:11:54Z |
| `8f7c43f7538de91c7ee55a5faf5a34aa8761d644` | `50699561004` | **in_progress** — NOT claimed green | 00:14:54Z → 00:15:03Z |
| `4648159b2a98ccf774302a0d19a6aa34091b841e` | `50699627320` | **in_progress** — NOT claimed green | 00:15:26Z → 00:15:34Z |

**Counts:** 11 completed success + 0 completed failure + 5 in_progress + 0 queued = 16 runs across 16 heads. **Failing test names in completed window:** none. **Follow-up:** none proven; if a later run fails, record exact run ID/head SHA/job/step/failing test name for a follow-up lane. **Local verification:** A195 is docs/evidence-only (0 code/test/workflow/frontend/UI files changed), so no new full Python suite was run; `git diff --check` clean.
