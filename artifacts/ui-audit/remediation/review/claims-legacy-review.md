# Independent claims and legacy review

Read-only product review. No credentials read, real provider requests, browser actions or full-suite rerun. Focused claims tests: 6 PASS; legacy tests: 3 PASS (logs alongside this report). Additional injected-provider probes use fake environment credentials with socket.connect forbidden; evidence: claims-independent-probes.json.

## P1 residual: unrelated negation still authorizes known affirmative predicates

The original forged “Verified road closure has halted the mine.” now correctly returns error, empty narrative, rejected guard and not_established operational flags after two mocked requests. This closes the exact initial reproduction.

However, `corridor_lifeline/mining_claims.py:73,82–84` treats any matching negation anywhere in the local clause as exemption from the positive assertion screen. Both roles accept “The road is closed because rain remains unverified.” and “No evidence of rain means the mine has halted.”, preserving those statements as a completed narrative after four mocked requests. The negation qualifies rain evidence, not the affirmative road/mine predicate. “No evidence of rain the road is closed.” and “Rain is unconfirmed the road is closed.” also pass. These are concrete scoping errors for predicates the guard explicitly targets, not merely obscure synonyms beyond its disclosed lexical scope.

Required fix: avoid a clause-global negative exemption for an affirmative operational predicate; explicitly test unrelated-topic negation before and after the assertion, alongside genuine denial/conditional warning controls. Broad semantic grounding remains PARTIAL regardless of these lexical regressions. The hard-coded not_established authority metadata is valuable and must remain; passing a filter cannot imply semantic truth. Current completion event still says “validated evidence-linked model findings” (`mining_ai.py:83`); qualify as schema/citation/lexical screening to avoid implying factual verification.

## Legacy status

The fixed local URL, 0.75-second request timeout, 2048-byte response bound, exact service/version/ui_ready checks, cloud-origin early return, fixed frontend href check, and unavailable-link removal are present. Three tests pass. Separate interface and incomplete shared-shell integration are honestly labeled.

P2 hardening gap: `corridor_lifeline/mining_legacy.py:19` uses urllib urlopen, which follows HTTP redirects by default and may use proxy environment settings. Thus a listener at the fixed local URL can redirect the check to another destination, contrary to the stated fixed-local-only check. No redirect/external request was executed during this audit. Reject redirects and bypass proxies for this health probe; retain destination identity checks. This is a local-listener threat prerequisite, not an exposed arbitrary URL parameter or demonstrated remote exploit. The socket timeout is a per-operation timeout rather than a strict total wall-clock deadline.

No product edits included. Original audit artifacts remain unchanged.
