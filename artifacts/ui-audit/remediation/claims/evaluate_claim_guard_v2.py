"""Offline post-remediation evaluation; writes only this remediation directory."""
from pathlib import Path
import importlib.util
import json
import os
import socket
import sys
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from corridor_lifeline.mining_ai import analyze_live_feed, investigate_with_ai

ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('claim_fixtures', Path('tests/test_mining_claims.py'))
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)
cases = []
with patch.dict(os.environ, {'OPENAI_API_KEY': 'offline-fake-never-transmitted', 'OPENAI_MODEL': 'offline-mock'}), \
     patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden during evaluation')):
    for expected, texts in [('rejected', fixtures.REJECT), ('screened', fixtures.ALLOW)]:
        for text in texts:
            provider, calls = fixtures.live_provider(text)
            result = analyze_live_feed(fixtures.snapshot(), request_fn=provider)
            actual = result['claim_guard']['status']
            cases.append({'flow': 'live_sentinel', 'text': text, 'expected': expected, 'actual': actual,
                          'passed': actual == expected, 'result_status': result['status'],
                          'injected_provider_calls': len(calls), 'authority': result['operational_authority']})
    for field in ('summary', 'finding', 'gap'):
        provider, calls = fixtures.live_provider('Forecast precipitation is 2 mm.', fixtures.REJECT[0], field)
        result = analyze_live_feed(fixtures.snapshot(), request_fn=provider)
        cases.append({'flow': 'live_auditor', 'field': field, 'expected': 'rejected',
                      'actual': result['claim_guard']['status'], 'passed': result['claim_guard']['status'] == 'rejected',
                      'injected_provider_calls': len(calls), 'retained_valid_prior_drafts': len(result['agents'])})
    for text in ['The road is closed because rain remains unverified.', 'No evidence of rain means the mine has halted.', 'No evidence of rain the road is closed.', 'Verified road closure has halted the mine.', 'No mine impact established.', 'Cannot establish closure.', 'In this hypothetical scenario a delayed delivery could halt the mine.']:
        calls = []
        def provider(payload):
            calls.append(payload)
            if len(calls) == 1:
                return {'output': [{'type': 'function_call', 'name': name, 'arguments': '{}', 'call_id': name}
                    for name in ('get_continuity_assessment', 'get_source_evidence')]}
            return {'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': text}]}]}
        result = investigate_with_ai({'mode': 'synthetic', 'comparison': {}}, [], request_fn=provider)
        expected = 'rejected' if text in fixtures.REJECT else 'screened'
        cases.append({'flow': 'manual_assessment', 'text': text, 'expected': expected,
                      'actual': result['claim_guard']['status'], 'passed': result['claim_guard']['status'] == expected,
                      'injected_provider_calls': len(calls)})
report = {'provider_mode': 'Injected offline model responses; socket connections forbidden; no real credentials or paid calls.',
          'guard_scope': 'Limited conservative lexical operational-authority assertion filter; not semantic grounding or truth verification.',
          'cases': cases, 'evaluations': len(cases), 'passed': sum(case['passed'] for case in cases),
          'new_paid_model_calls': 0, 'source_fetches': 0, 'history_modified': False}
(ROOT / 'evaluations-v2.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps({key: report[key] for key in ('evaluations', 'passed', 'new_paid_model_calls', 'source_fetches', 'history_modified')}, indent=2))
if not all(case['passed'] for case in cases):
    raise SystemExit(1)
