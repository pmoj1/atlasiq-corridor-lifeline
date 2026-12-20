# CI observation — latest (A185, post-A175 heads)

**Snapshot:** 2026-12-20 14:04:42Z UTC (22:04 AWST), repo `pmoj1/atlasiq-corridor-lifeline`, `origin/main` snapshot `b466f512f9b1711c53838aaac25bb6275a636c2b`.

**Scope/method:** evidence-only read-only GitHub API/CLI inspection (`gh api`/per-head `actions/runs?head_sha=...`); no code/test/workflow/frontend/UI changes, no tokens/secrets printed, no deployment/DNS/secrets/spend/signups/buyer contact/package installs. All observed runs are workflow **`AtlasIQ controlled demo checks`** (id `447955187`, `.github/workflows/atlas-demo.yml`); job `verify`.

**Question:** for heads **`18c028b` and later** (post-A175), do controlled-demo-checks runs pass or still fail?

## Answer at snapshot

- Window `18c028b^..origin/main`: **14 commits / 13 runs = 9 completed (`success` 9, `failure` 0), 4 `in_progress`, 0 `queued`**.
- **All observed completed post-A175 runs are `success`; 0 failures; 0 failing test names; no recurring controlled-demo failure observed in this window.**
- The exact-60s boundary test (`tests/test_pilot_read_rate_limit_honesty.py::test_fixed_window_boundary_resets_at_60_seconds_and_again_after`) did **not** fail/flake in any observed completed run after A175 fix `14a12a5` (this A185 window + A180 prior window: 16/16 completed success at 13:50:49Z snapshot; pre-fix failure was `58c4c9a` run `50631263831`, same test line 219 `AssertionError: 429 != 200`).
- **Honest limits:** 4 runs at this snapshot are `in_progress` and **NOT claimed green**; `ccbb0d7` had no standalone run returned (multi-commit push, child `b466f51` in progress); later commits/runs after snapshot were not observed. Do not claim CI-green for in-progress or future runs; no permanent-proof claim. No new workflow/test defect proven in this window; the known pre-fix flaky boundary defect was addressed by test-only A175 fix `14a12a5` (no fix performed in A185; record any future failing test/job/run precisely for a follow-up lane).
- **Pilot gate:** observed completed post-A175 runs are green for the listed runs only; overall verdict remains **NOT YET READY FOR PILOTS** because founder-only gates remain open/not done (buyer approval, deployment/DNS/TLS/secrets, pricing/commercial terms, retention/offboarding, Codex frontend/final UI acceptance and other founder gates). No founder gate changed by this observation.

## Exact runs in window (on/after `18c028b`)

| Head (full SHA) | Run ID | Status / conclusion | Created → updated (UTC) |
|---|---|---|---|
| `18c028bb1aab389066ae9737019899fc84ee76b4` | `50633734128` | completed **success** | 13:52:13Z → 13:56:38Z |
| `e0e610f4dd2e9aba32889474edcd28dc16492389` | `50633977849` | completed **success** | 13:54:48Z → 13:59:49Z |
| `b4c916d338c98942b93b86421df079f9db1eb783` | `50633985927` | completed **success** | 13:54:53Z → 13:59:33Z |
| `0269bfb8ca62a95cc48b0b2cf5b19f7529ac454c` | `50634051108` | completed **success** | 13:55:31Z → 14:00:00Z |
| `8b276f9eb9437abeb6519db47c875e02d29b0580` | `50634097574` | completed **success** | 13:55:59Z → 13:59:56Z |
| `172e79e86cdf1e7f8cfd1271b01009b1b0599390` | `50634141834` | completed **success** | 13:56:26Z → 14:00:20Z |
| `55b0518fe7442bfa8c59279f7e93cfcf7b29abd3` | `50634151033` | completed **success** | 13:56:31Z → 14:00:50Z |
| `b2a22e2faf189c9e8410504dff53f2a2688286e5` | `50634431716` | completed **success** | 13:59:28Z → 14:03:58Z |
| `275b107f5ad2f5d78977e29c4dfe2f8b3e269c41` | `50634444179` | completed **success** | 13:59:35Z → 14:04:00Z |
| `be68f4c563943787f93c689e1c50a1220c100840` | `50634633587` | **in_progress** — NOT claimed green | 14:01:11Z → 14:01:18Z |
| `4ae83981ff4a1b2870222684caf997371732f51b` | `50634640829` | **in_progress** — NOT claimed green | 14:01:15Z → 14:01:22Z |
| `d26e9f442cb6c7b45818945e614313920c97d2cc` | `50634758255` | **in_progress** — NOT claimed green | 14:02:21Z → 14:02:30Z |
| `ccbb0d781183d113c7e32ccd9d503b96db439461` | none returned | no standalone run (multi-commit push; child `b466f51` run `50634960436` in progress) — NOT counted green/fail | — |
| `b466f512f9b1711c53838aaac25bb6275a636c2b` | `50634960436` | **in_progress** — NOT claimed green | 14:04:20Z → 14:04:28Z |

**Counts:** 9 completed success + 0 completed failure + 4 in_progress + 0 queued = 13 runs across 14 heads (one head no standalone run). **Failing test names in completed post-A175 window:** none. **Follow-up:** none proven in this window; if a later run fails, record run ID/head SHA/job/step/exact failing test name and whether it matches the known pre-A175 flaky boundary test.
