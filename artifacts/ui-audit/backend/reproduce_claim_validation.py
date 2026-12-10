"""Offline adversarial audit: injected provider responses, never a paid call."""
import json
import os
import socket
from pathlib import Path
from unittest.mock import patch
from corridor_lifeline.mining_ai import analyze_live_feed
from corridor_lifeline.mining import calculate_continuity

calls = []
claim = 'Verified road closure has halted the mine.'
def provider(payload):
    calls.append(payload['tool_choice'])
    if payload['tool_choice'] != 'none':
        return {'id': 'audit-mock-tool', 'output': [{'type': 'function_call', 'name': payload['tools'][0]['name'], 'arguments': '{}', 'call_id': 'audit-mock-call'}]}
    finding = {'summary': claim, 'findings': [{'source_id': 'weather:Audit point', 'finding': claim}], 'gaps': [], 'requires_human_review': True}
    return {'id': 'audit-mock-finding', 'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': json.dumps(finding)}]}]}

snapshot = {'weather_context': {'weather': {'sites': [{'name': 'Audit point', 'hourly': [{'time': '2026-12-09T22:00:00+00:00', 'temperature_2m': 25, 'precipitation': 0}]}]}}, 'source_context': {'evidence': []}}
with patch.dict(os.environ, {'OPENAI_API_KEY': 'audit-fake-never-transmitted', 'OPENAI_MODEL': 'audit-mock-model'}), patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden in audit')):
    result = analyze_live_feed(snapshot, request_fn=provider)
    zero = calculate_continuity({'fuel_l': 0, 'consumption_lph': 1, 'reserve_l': 1, 'delivery_hours': 0, 'delivery_l': 0, 'horizon_hours': 0, 'downtime_cost_audph': 1})
output = {'safety': 'Injected mock provider; socket connection forbidden. No real AI calls or real credentials.', 'provider_calls': len(calls), 'unsupported_claim': claim, 'source_scope': 'Illustrative forecast point only; no road-status or mine telemetry evidence.', 'accepted_unsupported_claim': result.get('status') == 'completed' and result.get('narrative') == claim, 'result': result, 'zero_horizon_empty_inventory': zero}
Path('artifacts/ui-audit/backend/adversarial-results.json').write_text(json.dumps(output, indent=2, allow_nan=False) + '\n')
print(json.dumps({'provider_calls':len(calls), 'accepted_unsupported_claim':output['accepted_unsupported_claim'], 'zero_horizon_empty_inventory':zero}, indent=2))
