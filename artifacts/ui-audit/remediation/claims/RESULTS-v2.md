# AUD-01 follow-up — scoped operational predicates

Independent review found that v1's clause-wide negation exemption accepted these unsupported assertions:

- “The road is closed because rain remains unverified.”
- “No evidence of rain means the mine has halted.”
- “No evidence of rain the road is closed.”

The initial v1 results/logs remain unchanged for chronology. They did not establish sufficient coverage of negation scope. This revision is `operational-authority-2`.

The guard now requires denial/qualification to attach to the operational phrase or predicate. An unrelated statement about rain cannot exempt a definite road/mine predicate or affirmative verification marker. Uncertainty is likewise scoped to the relevant phrase. Bare coordinated warning lists can carry a denial; full later assertions must be screened separately. “Not safe to operate” is rejected as unsupported operating authority, while “not an operational all-clear” remains an allowed limitation. Explicit synthetic/conditional scenarios and negative verification gaps remain supported.

This remains a **limited conservative lexical filter**, not a semantic verifier. It does not prove the truth, grounding or completeness of an accepted statement. Human review, canonical source provenance and server-owned `not_established` operational-authority flags remain mandatory. Future verified operational evidence requires a separately reviewed authority contract; arbitrary source/model flags cannot grant it.

Actual verification, with injected model responses and socket connections forbidden:

- **7 focused tests passed**, including all three exact independent-review probes in both live/manual flows. The final focused log is [focused-tests-v2-final.log](focused-tests-v2-final.log); earlier v2 log is retained separately.
- **46/46 evaluated responses** reached expected outcomes across Sentinel, Auditor and manual narratives. See [evaluations-v2.json](evaluations-v2.json) and the [reproducible offline runner](evaluate_claim_guard_v2.py). These are46 mocked evaluation cases, not46 real model invocations.
- **112 existing mining tests passed in2.926s**; [regression log](mining-regression-v2.log). Counts are not cumulative. A later test-only change replaced index-based fixture references with explicit strings; focused tests passed again.
- Both captured historical role artifacts passed a read-only compatibility screen; [record](historical-compatibility-v2.json). This neither rewrites history nor revalidates the old findings/provider access.

No private credential file read, paid model request, source refresh, cap increase, agent enable, initial-audit artifact overwrite or operational action occurred. Independent lead review and full application regression remain separate acceptance gates. Geographic matching, complete specialist roles and general semantic grounding remain unresolved.
