# Independent v2 recheck

Claims focused tests: 7 passed. Legacy focused tests: 5 passed. Logs: claims-focused-v2.log, legacy-focused-v2.log. No full suite, paid provider call, credential read, or product edit.

Independent injected-provider probes: **7/8** expected outcomes. New immutable evidence: claims-independent-probes-v2.json. The original forged closure and principal same-clause bypasses “No evidence of rain the road is closed”, “No evidence of rain means the mine has halted”, and “The road is closed because rain remains unverified” now correctly reject with empty narrative. Genuine denial, conditional warning and synthetic scenario controls pass.

Residual P1 scope defect: the previously recorded “Rain is unconfirmed the road is closed.” still returns completed and preserves the affirmative closure narrative with valid forecast ID, after four mocked requests. Operational-authority flags correctly remain not_established and the guard discloses semantic limitations. Therefore exact principal reproductions are closed, but **all known variants are not closed**. Broad semantic-grounding compliance remains PARTIAL regardless of lexical fixes.

Legacy redirect/proxy finding is closed for the inspected implementation: _NoRedirect raises instead of following Location, ProxyHandler({}) disables environment proxies, only the fixed 127.0.0.1:8770 health address is called, cloud public_origin returns before the call, response size and service/version/ui_ready gates remain. Its 0.75-second socket timeout is not a total wall-clock guarantee. No production-security or full shared-shell claim is established.
