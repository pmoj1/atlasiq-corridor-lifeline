# AUD-01 operational-authority remediation

Current read-only live-feed and manual-assessment tools do not establish road closure, geographic disruption, mine impact, operating safety, supplier confirmation or realised loss. The server now attaches those explicit `not_established` flags, mandatory human review, and a versioned limited-screening notice to new model results. Model/source-supplied flags cannot grant authority.

`mining_claims.py` conservatively screens local propositions before accepting each Sentinel/Auditor draft or a manual investigation narrative as completed. A valid canonical citation ID alone no longer permits the reproduced assertion “Verified road closure has halted the mine.” Affirmative operational claims in summaries, findings or gaps are rejected, not rendered as completed findings. Earlier valid partial drafts can remain visible on an error; the rejected draft/narrative is not accepted. Model request receipts and errors remain available.

Scope and limitations:

- This is a deliberately limited lexical assertion guard, **not proof of semantic truth, source authenticity or complete factual grounding**. Obfuscated/paraphrased unsupported content may evade a lexical filter; conservative false-positive rejection is possible. Passing findings still require a person to inspect original evidence.
- Unicode compatibility/zero-width normalization and clause-local checks cover evaluated bypasses. Negation or uncertainty in an earlier sentence/contrast clause does not automatically authorise a later affirmative claim. Explicit negative warning lists and weather-only interpretations remain supported.
- Current source tools cannot upgrade operational authority. Any future verified operational source needs a separately reviewed typed authority/evidence contract; arbitrary input flags are insufficient.
- No historical findings were rewritten, no fresh provider verification claimed, no credentials read, no source refresh, paid model call, agent enable or cap increase performed. Initial audit/reproduction artifacts remain unchanged. Only new remediation artifacts are written here.

Verification:

- `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests -p test_mining_claims.py -v`: **6 tests passed**, with subcases for canonical-valid-ID fabricated claims; mixed clauses; generic “no gaps” laundering; Unicode/zero-width variants; summary/finding/gap laundering; source instruction injection; both live roles and manual assessment; and permitted uncertainty/negation/weather statements. See [focused log](focused-tests.log).
- [Standalone offline evaluation](evaluate_claim_guard.py): **35/35 evaluated responses passed expected outcomes**. These are injected-response evaluations, not35 paid runs. See [case-level results](evaluations.json).
- Existing captured Sentinel/Auditor historical texts were read and screened successfully without any mutation. This is compatibility screening, not fresh model execution or factual revalidation.
- `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests -p 'test_mining*.py' -q`: **108 tests passed** before this artifact write; repeated run log is [here](mining-regression.log). Counts are not cumulative.

Independent lead review and wider UI/full-regression checks remain separate acceptance gates. Missing geographic impact matching, complete role coverage and enterprise controls are not solved by this guard.
