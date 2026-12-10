# Independent review of lead status/freshness changes

10 December 2026; review only. Reviewed current `mining_monitor.py` timestamp/coverage policy, the lightweight `mining.js` monitor controller, and `live-agents.js` attempt-count formatting against their actual regression tests. No blocker found in this bounded change. This is not a whole-system or WCAG approval.

The forecast policy independently requires a retrieval within one hour (five-minute future-clock tolerance) and a current hourly frame at every point. It no longer ages the whole retained series by its earliest frame. Latest-check errors, invalid timestamps, missing current frames and old retrievals remain stale. Partial measurements and original source timestamps are retained; model initialization remains unknown. The one-hour thresholds remain a conservative policy choice, not a provider observation guarantee.

The lightweight controller updates monitor state and command-footer copy even when Intelligence is hidden; heavy weather charts remain view-gated. A failed status request retains prior state rather than inventing a successful refresh. Invalid or null model-attempt counts render Unknown, while a genuine zero remains zero.

Fresh commands executed: `.venv/bin/python -m unittest discover -s tests -p 'test_mining_freshness.py' -v` — 9 passed; explicit bundled Node `--test tests/frontend-*.test.cjs` — 11 passed (3 formatter, 5 monitor, 3 attempt count). These tests execute actual extracted frontend functions, not a browser accessibility or visual test. No provider/model request, product mutation or main-process restart was performed by this review.
