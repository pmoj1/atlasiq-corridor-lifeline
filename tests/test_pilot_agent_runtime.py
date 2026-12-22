"""Synthetic tests for bounded pilot LLM/agent runtime (A509).

Pure synthetic fixtures only: temp private SQLite on SSD, deterministic fake
clock/id generator, injected in-process fake LLM transport (no network/provider
calls), no real people, customers, emails, secrets or external actions.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline.mining_ai import ModelBudgetError
from corridor_lifeline.pilot_agent_runtime import (
    AgentAuditLedger,
    AgentRuntimeError,
    AgentValidationError,
    ApprovalError,
    DEFAULT_TOOL_NAMES,
    CORE_TOOL_NAMES,
    CONSEQUENTIAL_TOOL_NAMES,
    PilotAgentRuntime,
    RunBudget,
    ToolRegistry,
    ToolRegistryError,
    ToolSpec,
    ToolValidationError,
    default_registry,
    redact,
)

SECRET = 'SYNTHETIC_A509_SECRET_DO_NOT_ECHO'
EMAIL = 'buyer.synthetic@example.invalid'
PHONE = '+61 412 345 678'
PHONE_LOCAL = '0400 123 456'
APPROVAL_SECRET = 'SYNTHETIC_A509_APPROVAL_SECRET_DO_NOT_ECHO'


class FakeClock:
    def __init__(self, start=1000.0):
        self.value = start
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return '2026-12-23T01:00:00+00:00'


class DeterministicIds:
    def __init__(self):
        self.counts = {}

    def __call__(self, prefix):
        value = self.counts.get(prefix, 0) + 1
        self.counts[prefix] = value
        return prefix + f'{value:024x}'


class FakeTransport:
    """In-process fake LLM transport; records payloads and never calls out."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, payload):
        self.calls.append(copy.deepcopy(payload))
        if not self.responses:
            raise AssertionError('Fake transport received an unexpected extra request')
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return copy.deepcopy(item)


def fake_response(*, calls=None, text=None, tokens=100, status='completed',
                  cost_micros=None, response_id='resp_synthetic'):
    output = []
    for index, (name, arguments) in enumerate(calls or []):
        output.append({
            'type': 'function_call',
            'call_id': f'call_{index}',
            'name': name,
            'arguments': json.dumps(arguments),
        })
    if text is not None:
        output.append({
            'type': 'message', 'role': 'assistant',
            'content': [{'type': 'output_text', 'text': text}],
        })
    usage = {'input_tokens': tokens // 2,
             'output_tokens': tokens - tokens // 2,
             'total_tokens': tokens}
    if cost_micros is not None:
        usage['cost_micros'] = cost_micros
    response = {'id': response_id, 'model': 'fake-injected-model',
                'output': output, 'usage': usage}
    if status is not None:
        response['status'] = status
    return response


class RuntimeTests(unittest.TestCase):
    def make_runtime(self, *, registry=None, allowlist=None, handlers=None,
                     path=None, clock=None, ids=None, **kwargs):
        temp = None
        if path is None:
            path = ':memory:'
        elif str(path) != ':memory:':
            path = Path(path)
        runtime = PilotAgentRuntime(
            registry=registry, allowlist=allowlist, handlers=handlers,
            audit_path=path, now=clock or FakeClock(),
            id_generator=ids or DeterministicIds(), **kwargs)
        self.addCleanup(runtime.close)
        return runtime, (None if str(path) == ':memory:' else Path(path)), temp

    def test_bounded_loop_tool_allowlist_and_audit_trail(self):
        calls = []

        def watcher_spy(args, context):
            calls.append((copy.deepcopy(args), copy.deepcopy(context)))
            return {'tool': 'watcher.scan', 'items': [{'label': 'synthetic-signal'}],
                    'mode': 'read_only'}

        registry = default_registry(handlers={'watcher.scan': watcher_spy})
        # Registry allowlist is closed: unknown registration/lookup is rejected.
        with self.assertRaises(ToolRegistryError):
            registry.register(ToolSpec('evil.tool', 'Not allowed', lambda a, c: {}))
        with self.assertRaises(ToolValidationError):
            registry.get('evil.tool')
        with self.assertRaises(ToolRegistryError):
            ToolRegistry(['watcher.scan'], [ToolSpec(
                'other.tool', 'Not allowlisted', lambda a, c: {})])
        self.assertEqual(
            [d['name'] for d in default_registry(
                allowlist=['watcher.scan', 'brief.compose']).definitions()],
            ['watcher.scan', 'brief.compose'])

        transport = FakeTransport([
            fake_response(calls=[
                ('watcher.scan', {'focus': 'corridor'}),
                ('evil.not_allowed', {}),
                ('watcher.scan', {'bad': 'field'}),
            ]),
            fake_response(calls=[('brief.compose', {'title': 'Synthetic draft'})]),
            fake_response(text='Draft summary for human review: synthetic signal notes were read; no external action was taken.'),
        ])
        runtime, path, _ = self.make_runtime(registry=registry)
        result = runtime.run(
            'Prepare a draft synthetic corridor watch summary.',
            context={'signals': [{'label': 'synthetic-signal', 'state': 'caller-supplied'}],
                     'brief_sections': [{'title': 'Synthetic section', 'body': 'draft input'}]},
            budget=RunBudget(max_tokens=32000, max_model_requests=4, max_tool_calls=6),
            transport=transport,
            tool_names=['watcher.scan', 'brief.compose'],
        )
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['execution_mode'], 'llm')
        self.assertIsNone(result['fallback_reason'])
        self.assertEqual(result['external_actions'], 'none')
        self.assertFalse(result['executed_external_action'])
        self.assertEqual(result['receipts'][0]['response_id'], 'resp_synthetic')
        self.assertEqual(result['budget_accounting']['model_requests'], 3)
        self.assertEqual(result['budget_accounting']['tool_calls'], 2)
        self.assertEqual(result['budget_accounting']['tokens_used'], 300)
        self.assertEqual(result['budget_accounting']['micros_per_token'], 0)
        self.assertEqual(result['receipts'][0]['usage']['total_tokens'], 100)
        self.assertEqual(list(result['tool_outputs']), ['watcher.scan', 'brief.compose'])
        self.assertEqual(result['tool_outputs']['watcher.scan']['items'][0]['label'],
                         'synthetic-signal')
        self.assertIn('no external action was taken', result['narrative'])
        self.assertTrue(result['requires_human_review'])
        self.assertTrue(all(v == 'not_established'
                            for v in result['operational_authority'].values()))
        # Disallowed tool and invalid arguments never invoke the handler.
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], {'focus': 'corridor'})
        kinds = [event['kind'] for event in result['events']]
        self.assertEqual(kinds.count('prompt'), 3)
        self.assertEqual(kinds.count('tool_call'), 2)
        self.assertEqual(kinds.count('tool_result'), 2)
        self.assertEqual(kinds.count('tool_blocked'), 2)
        self.assertEqual(kinds.count('model_accepted'), 1)
        self.assertEqual(kinds[-1], 'run_completed')
        blocked = [event for event in result['events'] if event['kind'] == 'tool_blocked']
        self.assertTrue(all(event['payload']['reason'] == 'tool_validation_failed'
                            for event in blocked))
        # Prompts record the bounded instructions/tools/input redacted in audit.
        prompts = [event for event in result['events'] if event['kind'] == 'prompt']
        self.assertIn('instructions', prompts[0]['payload']['payload'])
        self.assertEqual([tool['name'] for tool in prompts[0]['payload']['payload']['tools']],
                         ['watcher.scan', 'brief.compose'])
        self.assertTrue(all(tool['name'] not in ('dispatch.request', 'spend.request', 'lodge.request')
                            for tool in prompts[0]['payload']['payload']['tools']))
        # Persisted ledger matches returned run.
        stored = runtime.get_run(result['run_id'])
        self.assertEqual(stored['status'], 'completed')
        self.assertEqual([event['kind'] for event in stored['events']], kinds)
        self.assertEqual(runtime.list_runs()[0]['run_id'], result['run_id'])

    def test_token_and_cost_budgets_block_and_fallback(self):
        # Token preflight blocks before any transport call.
        transport = FakeTransport([fake_response(text='Draft for human review; no external action taken.')])
        runtime, _, _ = self.make_runtime()
        result = runtime.run(
            'Synthetic budget preflight objective.', context={'signals': []},
            budget=RunBudget(max_tokens=100, max_model_requests=4, max_tool_calls=5),
            transport=transport)
        self.assertEqual(len(transport.calls), 0)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['execution_mode'], 'deterministic_fallback')
        self.assertEqual(result['fallback_reason'], 'token_budget_exhausted')
        self.assertEqual(result['budget_accounting']['tokens_used'], 0)
        self.assertEqual(result['receipts'], [])
        self.assertIn('budget_blocked', [e['kind'] for e in result['events']])

        # Provider-reported token overrun retains receipt, blocks further calls.
        transport = FakeTransport([
            fake_response(calls=[('watcher.scan', {})], tokens=25000),
            fake_response(text='Draft for human review; no external action taken.'),
        ])
        runtime, _, _ = self.make_runtime()
        result = runtime.run(
            'Synthetic overrun objective.', context={'signals': []},
            budget=RunBudget(max_tokens=20000, max_model_requests=4, max_tool_calls=5),
            transport=transport)
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(len(result['receipts']), 1)
        self.assertEqual(result['fallback_reason'], 'token_budget_exceeded')
        self.assertEqual(result['execution_mode'], 'deterministic_fallback')
        self.assertEqual(result['budget_accounting']['tokens_used'], 25000)
        self.assertIn('budget_exceeded', [e['kind'] for e in result['events']])
        self.assertIn('watcher.scan', result['tool_outputs'])  # fallback still safe

        # Cost preflight with caller-supplied rate; no invented provider pricing.
        transport = FakeTransport([fake_response(text='Draft for human review; no external action taken.')])
        runtime, _, _ = self.make_runtime()
        result = runtime.run(
            'Synthetic cost preflight objective.', context={'signals': []},
            budget=RunBudget(max_tokens=32000, max_cost_micros=1000,
                             micros_per_token=1000, max_tool_calls=3),
            transport=transport)
        self.assertEqual(len(transport.calls), 0)
        self.assertEqual(result['fallback_reason'], 'cost_budget_exhausted')
        self.assertEqual(result['budget_accounting']['cost_micros_used'], 0)

        # Reported cost overrun blocks after first call and retains receipt.
        transport = FakeTransport([
            fake_response(text='Draft for human review; no external action taken.',
                          tokens=100, cost_micros=6000),
            fake_response(text='Second response must not be requested.'),
        ])
        runtime, _, _ = self.make_runtime()
        result = runtime.run(
            'Synthetic reported cost objective.', context={'signals': []},
            budget=RunBudget(max_tokens=32000, max_cost_micros=5000,
                             micros_per_token=0, max_tool_calls=3),
            transport=transport)
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(len(result['receipts']), 1)
        self.assertEqual(result['fallback_reason'], 'cost_budget_exceeded')
        self.assertEqual(result['budget_accounting']['cost_micros_used'], 6000)

        # Model request allowance stops a tool loop before the next request.
        transport = FakeTransport([
            fake_response(calls=[('watcher.scan', {})]),
            fake_response(text='Second response must not be requested.'),
        ])
        runtime, _, _ = self.make_runtime()
        result = runtime.run(
            'Synthetic request cap objective.', context={'signals': []},
            budget=RunBudget(max_tokens=32000, max_model_requests=1, max_tool_calls=5),
            transport=transport)
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(result['fallback_reason'], 'model_request_limit')
        self.assertEqual(result['execution_mode'], 'deterministic_fallback')

        # Tool call allowance caps both model tool calls and fallback tools.
        transport = FakeTransport([
            fake_response(calls=[('watcher.scan', {}), ('brief.compose', {'title': 'x'})]),
        ])
        runtime, _, _ = self.make_runtime()
        result = runtime.run(
            'Synthetic tool cap objective.', context={'signals': [], 'brief_sections': []},
            budget=RunBudget(max_tokens=32000, max_model_requests=4, max_tool_calls=1),
            transport=transport)
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(result['fallback_reason'], 'tool_call_limit')
        self.assertEqual(result['budget_accounting']['tool_calls'], 1)
        self.assertEqual(result['execution_mode'], 'deterministic_fallback')

    def test_human_approval_gate_never_executes_consequential_actions(self):
        read_calls = []
        consequential_calls = []

        def read_handler(args, context):
            read_calls.append(copy.deepcopy(args))
            return {'ok': True}

        def consequential_handler(args, context):
            consequential_calls.append(copy.deepcopy(args))
            raise AssertionError('Consequential handler must never be called')

        registry = ToolRegistry(
            ['watcher.scan', 'dispatch.api', 'spend.api'],
            [
                ToolSpec('watcher.scan', 'Synthetic read-only tool.', read_handler,
                         ('focus',), 'read_only'),
                ToolSpec('dispatch.api', 'Synthetic dispatch request; never executed.',
                         consequential_handler, ('note',), 'consequential', True),
                ToolSpec('spend.api', 'Synthetic spend request; never executed.',
                         consequential_handler, (), 'consequential', True),
            ],
        )
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / 'approval.sqlite3'
        runtime, path, _ = self.make_runtime(registry=registry, path=path)
        transport = FakeTransport([
            fake_response(calls=[('dispatch.api', {'note': 'synthetic dispatch request'})]),
        ])
        result = runtime.run(
            'Prepare a synthetic draft dispatch request for approval.',
            context={'signals': []}, transport=transport,
            tool_names=['watcher.scan', 'dispatch.api', 'spend.api'])
        self.assertEqual(result['status'], 'awaiting_approval')
        self.assertEqual(result['execution_mode'], 'approval_gate')
        self.assertEqual(consequential_calls, [])
        self.assertEqual(result['approval']['status'], 'pending')
        self.assertEqual(result['approval']['tool'], 'dispatch.api')
        self.assertEqual(result['approval']['arguments'], {'note': 'synthetic dispatch request'})
        self.assertFalse(result['approval']['executed'])
        self.assertEqual(result['approval']['external_execution'], 'none')
        self.assertFalse(result['executed_external_action'])
        self.assertEqual(result['external_actions'], 'none')
        approval_id = result['approval']['approval_id']
        self.assertEqual(runtime.get_approval(approval_id)['status'], 'pending')
        kinds = [event['kind'] for event in result['events']]
        self.assertIn('approval_requested', kinds)
        self.assertNotIn('tool_result', kinds)
        self.assertEqual([e for e in result['events'] if e['kind'] == 'tool_result'], [])
        # Only the approval-gated call happened; no handler was called.
        self.assertEqual(read_calls, [])
        self.assertEqual(consequential_calls, [])

        # Human rejects; decision is immutable and still never executes.
        rejected = runtime.decide_approval(
            result['run_id'], approval_id, 'rejected', EMAIL,
            'Synthetic rejection reason token=' + APPROVAL_SECRET)
        self.assertEqual(rejected['status'], 'rejected')
        self.assertEqual(rejected['approval']['status'], 'rejected')
        self.assertEqual(rejected['approval']['decided_by'], '[REDACTED_EMAIL]')
        self.assertIn('[REDACTED]', rejected['approval']['decision_reason'])
        self.assertNotIn(APPROVAL_SECRET, json.dumps(rejected))
        self.assertEqual(consequential_calls, [])
        with self.assertRaises(ApprovalError) as ctx:
            runtime.decide_approval(result['run_id'], approval_id, 'approved',
                                    'reviewer', 'Second decision attempt')
        self.assertEqual(str(ctx.exception), 'Approval decision is final')
        with self.assertRaises(ApprovalError):
            runtime.decide_approval('run_missing', approval_id, 'approved',
                                    'reviewer', 'Wrong run')

        # Approved decision only marks human follow-up; handler is still untouched.
        transport = FakeTransport([
            fake_response(calls=[('spend.api', {})]),
        ])
        approved_run = runtime.run(
            'Prepare a synthetic draft spend request for approval.',
            context={}, transport=transport,
            tool_names=['watcher.scan', 'spend.api'])
        self.assertEqual(approved_run['status'], 'awaiting_approval')
        approved = runtime.decide_approval(
            approved_run['run_id'], approved_run['approval']['approval_id'],
            'approved', 'human.reviewer', 'Synthetic approval reason')
        self.assertEqual(approved['status'], 'approved_for_human_action')
        self.assertEqual(approved['approval']['status'], 'approved')
        self.assertFalse(approved['approval']['executed'])
        self.assertEqual(approved['approval']['external_execution'], 'none')
        self.assertIn('Approved for human external handling only', approved['handoff'])
        self.assertEqual(consequential_calls, [])
        self.assertEqual(result['external_actions'], 'none')
        # Default registry declares the three consequential names as gated.
        self.assertEqual(CONSEQUENTIAL_TOOL_NAMES,
                         ('dispatch.request', 'spend.request', 'lodge.request'))
        self.assertTrue(set(CORE_TOOL_NAMES).issubset(set(DEFAULT_TOOL_NAMES)))
        default = default_registry()
        for name in CONSEQUENTIAL_TOOL_NAMES:
            spec = default.get(name)
            self.assertEqual(spec.side_effect, 'consequential')
            self.assertTrue(spec.requires_approval)
            self.assertIsNone(spec.handler)
        # No approval record or event leaks the synthetic secret/email.
        for suffix in ('', '-journal', '-wal', '-shm'):
            sidecar = Path(str(path) + suffix)
            if sidecar.exists():
                raw = sidecar.read_bytes()
                self.assertNotIn(APPROVAL_SECRET.encode(), raw)
                self.assertNotIn(EMAIL.encode(), raw)

    def test_deterministic_fallback_when_llm_unavailable_or_errors(self):
        transport = FakeTransport([])
        runtime, _, _ = self.make_runtime()
        context = {
            'signals': [{'label': 'synthetic-signal', 'state': 'caller-supplied'}],
            'predictions': [{'label': 'synthetic modelled runway', 'hours': 12}],
            'access': [{'subject': 'synthetic-role', 'route': 'synthetic-corridor'}],
            'brief_sections': [{'title': 'Synthetic section', 'body': 'draft'}],
            'chaser_note': 'Synthetic draft follow-up note.',
        }
        result = runtime.run('Synthetic fallback objective.', context=context)
        self.assertEqual(transport.calls, [])
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['execution_mode'], 'deterministic_fallback')
        self.assertEqual(result['fallback_reason'], 'llm_unavailable')
        self.assertEqual(result['receipts'], [])
        self.assertEqual(result['budget_accounting']['tokens_used'], 0)
        self.assertEqual(result['budget_accounting']['cost_micros_used'], 0)
        self.assertEqual(result['external_actions'], 'none')
        self.assertFalse(result['executed_external_action'])
        self.assertTrue(result['requires_human_review'])
        self.assertEqual(list(result['tool_outputs']), list(CORE_TOOL_NAMES))
        outputs = result['tool_outputs']
        self.assertEqual(outputs['watcher.scan']['count'], 1)
        self.assertEqual(outputs['watcher.scan']['basis'], 'caller_supplied_signals')
        self.assertEqual(outputs['predictor.forecast']['label'], 'modelled')
        self.assertFalse(outputs['predictor.forecast']['accuracy_claimed'])
        self.assertEqual(outputs['access.check']['authority'], 'caller_supplied_records_only')
        self.assertEqual(outputs['brief.compose']['mode'], 'draft')
        self.assertEqual(outputs['chaser.draft']['mode'], 'draft')
        self.assertFalse(outputs['chaser.draft']['sent'])
        self.assertEqual(outputs['chaser.draft']['external_calls'], 0)
        self.assertIn('Deterministic fallback summary', result['narrative'])
        events = result['events']
        kinds = [event['kind'] for event in events]
        self.assertEqual(kinds[0], 'run_started')
        self.assertIn('fallback_used', kinds)
        self.assertEqual(kinds[-1], 'run_completed')
        fallback_tools = [e for e in events if e['kind'] == 'tool_call']
        self.assertTrue(all(e['payload']['mode'] == 'deterministic_fallback'
                            for e in fallback_tools))
        self.assertNotIn('approval_requested', kinds)

        # Transport raising an exception falls back without leaking its text.
        error_text = ('synthetic transport failure token=' + SECRET +
                      ' email=' + EMAIL)
        transport = FakeTransport([RuntimeError(error_text)])
        result = runtime.run(
            'Synthetic transport failure objective.', context={'signals': []},
            transport=transport)
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['execution_mode'], 'deterministic_fallback')
        self.assertEqual(result['fallback_reason'], 'llm_transport_error')
        self.assertEqual(result['receipts'], [])
        raw = json.dumps(result) + json.dumps(runtime.list_events(result['run_id']))
        self.assertNotIn(SECRET, raw)
        self.assertNotIn(EMAIL, raw)
        self.assertNotIn('synthetic transport failure', raw)

        # Non-dict and incomplete responses also fall back safely with receipts kept.
        transport = FakeTransport(['not-a-dict'])
        result = runtime.run('Synthetic invalid response objective.', context={}, transport=transport)
        self.assertEqual(result['fallback_reason'], 'llm_response_invalid')
        self.assertEqual(len(transport.calls), 1)
        transport = FakeTransport([
            {'id': 'resp_1', 'model': 'fake', 'status': 'incomplete',
             'incomplete_details': {'reason': 'max_output_tokens'},
             'output': [], 'usage': {'total_tokens': 42}}])
        result = runtime.run('Synthetic incomplete response objective.', context={}, transport=transport)
        self.assertEqual(result['fallback_reason'], 'llm_output_limit')
        self.assertEqual(len(result['receipts']), 1)
        self.assertEqual(result['receipts'][0]['response_id'], 'resp_1')

    def test_claim_guard_and_secret_pii_redaction(self):
        # Unsupported operational-authority prose is rejected and never accepted.
        runtime, _, _ = self.make_runtime()
        transport = FakeTransport([fake_response(
            text='Road is closed and mine impact is verified. Supplier confirmed delivery.')])
        result = runtime.run(
            'Synthetic rejected claim objective.', context={'signals': []},
            transport=transport)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['execution_mode'], 'deterministic_fallback')
        self.assertEqual(result['fallback_reason'], 'claim_rejected')
        self.assertIn('Deterministic fallback summary', result['narrative'])
        raw = json.dumps(result)
        self.assertNotIn('Road is closed', raw)
        self.assertNotIn('Supplier confirmed', raw)
        rejected = [e for e in result['events'] if e['kind'] == 'validation_rejected']
        self.assertEqual(len(rejected), 1)
        self.assertTrue(rejected[0]['payload']['rejected_text_omitted'])
        self.assertIn('road_closure', rejected[0]['payload']['categories'])
        self.assertTrue(rejected[0]['payload']['rejected_text_sha256'])
        self.assertNotIn('Road is closed', json.dumps(rejected))

        # Secret/PII redaction across prompt, tool args/results, audit and DB bytes.
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / 'redaction.sqlite3'
        runtime, path, _ = self.make_runtime(path=path)
        objective = (f'Draft synthetic note with token={SECRET}, email {EMAIL}, '
                     f'phone {PHONE} and {PHONE_LOCAL}.')
        context = {
            'api_key': SECRET,
            'email': EMAIL,
            'phone': PHONE,
            'signals': [{'label': 'synthetic', 'note':
                         f'contact {EMAIL} on {PHONE} or {PHONE_LOCAL} token={SECRET}'}],
            'brief_sections': [{'title': 'synthetic', 'body': 'draft'}],
        }
        transport = FakeTransport([
            fake_response(calls=[('watcher.scan', {'focus': 'synthetic'})]),
            fake_response(text='Draft summary prepared for human review with no external action taken.'),
        ])
        result = runtime.run(
            objective, context=context, transport=transport,
            tool_names=['watcher.scan', 'brief.compose'])
        self.assertEqual(result['execution_mode'], 'llm')
        self.assertEqual(result['status'], 'completed')
        # Redaction markers present where the model/audit sees them.
        output_json = json.dumps(result['tool_outputs']['watcher.scan'])
        self.assertIn('[REDACTED]', output_json)
        self.assertIn('[REDACTED_EMAIL]', output_json)
        self.assertIn('[REDACTED_PHONE]', output_json)
        for sentinel in (SECRET, EMAIL, PHONE, PHONE_LOCAL, '412 345 678'):
            self.assertNotIn(sentinel, json.dumps(transport.calls))
            self.assertNotIn(sentinel, json.dumps(result))
            self.assertNotIn(sentinel.encode(), path.read_bytes())
            for suffix in ('-journal', '-wal', '-shm'):
                sidecar = Path(str(path) + suffix)
                if sidecar.exists():
                    self.assertNotIn(sentinel.encode(), sidecar.read_bytes())
        # The objective in the prompt was redacted before transport.
        first_prompt = transport.calls[0]
        self.assertNotIn(SECRET, json.dumps(first_prompt))
        self.assertNotIn(EMAIL, json.dumps(first_prompt))
        self.assertNotIn(PHONE, json.dumps(first_prompt))
        # Direct redaction helper covers nested keys and token assignments.
        cleaned = redact({'password': SECRET, 'nested': [f'token={SECRET}'],
                          'note': f'{EMAIL} {PHONE}'})
        self.assertEqual(cleaned['password'], '[REDACTED]')
        self.assertIn('[REDACTED]', cleaned['nested'][0])
        self.assertNotIn(EMAIL, cleaned['note'])
        self.assertNotIn(PHONE, cleaned['note'])

    def test_append_only_audit_persistence_and_fixed_errors(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name) / 'private_dir'
        path = base / 'audit.sqlite3'
        ids = DeterministicIds()
        runtime, path, _ = self.make_runtime(path=path, ids=ids)
        result = runtime.run(
            'Synthetic persistence objective.',
            context={'signals': [{'label': 'synthetic'}]},
            budget=RunBudget(max_tool_calls=2))
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['execution_mode'], 'deterministic_fallback')
        run_id = result['run_id']
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(base).st_mode), 0o700)

        # Reopen the same private SQLite file and read persisted audit trail.
        runtime.close()
        reopened = PilotAgentRuntime(audit_path=path, now=FakeClock(),
                                     id_generator=DeterministicIds())
        self.addCleanup(reopened.close)
        stored = reopened.get_run(run_id)
        self.assertEqual(stored['status'], 'completed')
        self.assertEqual(stored['narrative'], result['narrative'])
        self.assertEqual(list(stored['tool_outputs']), list(result['tool_outputs']))
        self.assertEqual(len(stored['events']), len(result['events']))
        self.assertEqual(len(reopened.list_events(run_id)), len(result['events']))
        self.assertEqual(reopened.list_runs()[0]['run_id'], run_id)

        # Append-only triggers reject direct UPDATE/DELETE on events.
        db = sqlite3.connect(path)
        try:
            event_id = stored['events'][0]['id']
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('UPDATE pilot_agent_events SET kind=? WHERE id=?',
                           ('tampered', event_id))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM pilot_agent_events WHERE id=?', (event_id,))
            db.rollback()
        finally:
            db.close()

        # Invalid requests fail with fixed secret-free messages and no raw echo.
        with self.assertRaises(AgentValidationError) as ctx:
            reopened.run('   ')
        self.assertEqual(str(ctx.exception), 'Objective must contain 1 to 2000 characters')
        with self.assertRaises(AgentValidationError) as ctx:
            reopened.run('x' * 2001)
        self.assertEqual(str(ctx.exception), 'Objective must contain 1 to 2000 characters')
        with self.assertRaises(AgentValidationError) as ctx:
            reopened.run('Valid objective', context={'bad': float('nan')})
        self.assertEqual(str(ctx.exception), 'Agent context must be JSON-serializable')
        with self.assertRaises(AgentValidationError) as ctx:
            reopened.run('Valid objective', context=['not', 'dict'])
        self.assertEqual(str(ctx.exception), 'Agent context must be an object')
        with self.assertRaises(AgentValidationError) as ctx:
            reopened.run('Valid objective', transport='not-callable')
        self.assertEqual(str(ctx.exception), 'Injected model transport must be callable')
        with self.assertRaises(ToolValidationError) as ctx:
            reopened.run('Valid objective', tool_names=['unknown.tool'])
        self.assertEqual(str(ctx.exception), 'Tool is not allowlisted')
        with self.assertRaises(AgentValidationError):
            reopened.run('Valid objective', budget=RunBudget(max_tokens=0))
        with self.assertRaises(AgentValidationError) as ctx:
            reopened.get_run('run_missing')
        self.assertEqual(str(ctx.exception), 'Agent run not found')
        with self.assertRaises(ApprovalError) as ctx:
            reopened.decide_approval(run_id, 'apr_missing', 'approved', 'human', 'reason')
        self.assertEqual(str(ctx.exception), 'Approval not found')

        # Custom read tool with oversized result is bounded and audited.
        def big_handler(args, context):
            return {'blob': 'x' * 10000}

        registry = ToolRegistry(
            ['big.read', 'dispatch.api'],
            [ToolSpec('big.read', 'Oversized synthetic read tool.', big_handler, (), 'read_only'),
             ToolSpec('dispatch.api', 'Synthetic approval tool.', None, (), 'consequential', True)])
        big_runtime, _, _ = self.make_runtime(registry=registry)
        transport = FakeTransport([
            fake_response(calls=[('big.read', {})]),
            fake_response(text='Draft summary for human review with no external action taken.'),
        ])
        big_result = big_runtime.run(
            'Synthetic oversized result objective.', context={}, transport=transport,
            tool_names=['big.read', 'dispatch.api'])
        self.assertTrue(big_result['tool_outputs']['big.read']['truncated'])
        self.assertGreater(big_result['tool_outputs']['big.read']['bytes'], 8192)
        self.assertTrue(big_result['tool_outputs']['big.read']['sha256'])
        result_events = [e for e in big_result['events'] if e['kind'] == 'tool_result']
        self.assertEqual(len(result_events), 1)
        self.assertTrue(result_events[0]['payload']['result']['truncated'])
        # Closed runtime rejects calls with fixed error.
        big_runtime.close()
        with self.assertRaises(AgentValidationError) as ctx:
            big_runtime.run('Valid objective')
        self.assertEqual(str(ctx.exception), 'Agent runtime is closed')


if __name__ == '__main__':
    unittest.main()
