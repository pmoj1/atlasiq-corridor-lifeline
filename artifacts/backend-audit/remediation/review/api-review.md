# Independent API/schema/unit review

Product read-only. No main-service changes, credential reads, browser actions or model/provider calls. No full-suite rerun.

Verdict: **no blocking defect established in the reviewed readiness/unit fixes**. Nine focused author tests independently passed. Eight additional independent isolated probes passed; exact source/outputs are api-independent-probes.py and api-independent-results.json, with api-focused-tests.log.

Additional probes cover filename spaces/question mark/hash/non-ASCII URI handling, missing-file readiness without file creation, a mandatory table replaced with a view, reordered positional columns, deliberately incompatible optional AI tables excluded from the core gate, uppercase currency metadata, and conflicting unit/currency fields inside contingency override delivery/burn rows. Rejected writes saved zero assessments; readiness preserved file hashes.

`mining_schema.py` safely constructs a percent-encoded file URI with mode=ro, enables query_only, closes the connection, checks mandatory table kind/exact column ordering/type/PK/required NOT NULL contracts, and returns sanitized unavailable/incompatible metadata. `api_v1.py:166–173` returns503 on failed core ledger compatibility and200 on a compatible core ledger. Optional lazy provider tables are intentionally excluded and no provider is fetched. This is a schema-compatibility probe, not migration support, all-row integrity, write-health, AI-service readiness or tenant-security proof. A view or reordered positional schema cannot falsely pass the tested gate.

`mining.py:21–42,146,272` rejects explicit unit/currency keys in canonical input/known delivery/burn/override structures before calculation or persistence. Typed Pydantic input/nested schedule models forbid unknown fields; option dictionaries pass through engine validation. Canonical published litres/litres-per-hour/elapsed-hours/AUD behavior remains supported; no conversion is implemented. The gate intentionally rejects even redundant explicit unit metadata rather than silently claiming support. This does not add actual multi-unit/time-zone operational measurement support.

Out-of-scope baseline pilot gates (identity/organization authorization, PostgreSQL migrations, source-to-hazard causal exposure) remain unresolved and are not closed by this review. Pending full integrated results belong to the lead report.
