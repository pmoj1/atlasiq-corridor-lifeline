"""A515/A519 pilot-gate proof: bounded LLM/agent runtime + tenant facade work together.

Synthetic private SQLite fixtures only; injected fake in-process LLM transport
only (no network/provider/LLM calls); no real customers, emails, phones,
secrets, permits, roads or suppliers; **NOT YET READY FOR PILOTS** retained.

Audit first (read-only):
- ``pilot_agent_runtime.PilotAgentRuntime`` exposes ``run(objective, *,
  context=None, budget=None, transport=None, tool_names=None, model=None)``,
  closed ``ToolRegistry(allowlist, specs)`` with strict bounded argument
  validation, default read-only/draft tools plus declaration-only
  consequential ``dispatch.request``/``spend.request``/``lodge.request``,
  immutable approval decisions, private append-only audit ledger, recursive
  redaction and zero-model deterministic fallback. No network/urllib client.
- ``pilot_agent_facade.PilotAgentFacade(path, now=...)`` opens the five
  existing tenant-scoped agent stores read-only and exposes ``facade_info``,
  ``agent_names``, ``summarize_agent``, ``tenant_summary``; every read filters
  by ``tenant_id`` and optional caller-supplied ``principal_tenant`` boundary
  mismatch raises fixed ``AgentFacadeNotFoundError('Tenant agent summary not
  found')`` (404) with no tenant/data echo. No mutation methods called.
- Existing A504/A510 facade tests cover standalone facade behavior; this gate
  proves runtime-rode integration paths without duplicating those assertions:
  allowlisted read-only tool -> tenant-scoped facade summary, cross-tenant and
  non-allowlisted denials fixed secret-free, approval-gated action never
  executes without approval, budget exhaustion deterministic fallback, audit
  redaction and facade/agent DB state unmutated. Tests-only; no production,
  ``mining_server.py``, OpenAPI, CLI, frontend/UI or sibling files edited.
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_agent_facade as facade
from corridor_lifeline import pilot_signal_watcher as signals
from corridor_lifeline.pilot_agent_runtime import (
    ApprovalError,
    PilotAgentRuntime,
    RunBudget,
    ToolRegistry,
    ToolRegistryError,
    ToolSpec,
    ToolValidationError,
)

BASE = datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc)
FACADE_NOW = BASE + timedelta(hours=5)
TENANT_A = 'tenant_a519_alpha'
TENANT_B = 'tenant_b519_beta'
SECRET = 'SYNTHETIC-A519-SECRET-DO_NOT_ECHO'
EMAIL = 'synthetic.a519.person@example.invalid'
PHONE = '+61 400 519 519'
APPROVAL_SECRET = 'SYNTHETIC-A519-APPROVAL_SECRET'
AUTH_SECRET = 'SYNTHETIC-A519-NOT-ALLOWLISTED'


class FixedClock:
    def __init__(self, value=FACADE_NOW):
        self.value = value

    def __call__(self):
        return self.value


def iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec='seconds')


def fixture(prefix):
    upper = prefix.upper()
    return {
        'id': f'RAW-{upper}-SIGNAL-ID',
        'road': f'RAW-{upper}-ROAD',
        'location': f'RAW-{upper}-LOCATION',
        'incident_type': 'Road closure',
        'closure_type': 'Closed in both directions',
        'status': 'Active',
        'title': f'RAW-{upper}-TITLE',
        'detail': f'RAW-{upper}-DETAIL',
        'updated_at': '23/12/2026 00:30:00',
    }


class FakeTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, payload):
        self.calls.append(copy.deepcopy(payload))
        if not self.responses:
            raise AssertionError('Fake transport received an unexpected request')
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return copy.deepcopy(item)


def fake_response(*, calls=None, text=None, tokens=100, status='completed',
                  cost_micros=None):
    output = []
    for index, (name, arguments) in enumerate(calls or []):
        output.append({
            'type': 'function_call', 'call_id': f'call_{index}',
            'name': name, 'arguments': json.dumps(arguments)})
    if text is not None:
        output.append({
            'type': 'message', 'role': 'assistant',
            'content': [{'type': 'output_text', 'text': text}]})
    usage = {'input_tokens': tokens // 2,
             'output_tokens': tokens - tokens // 2,
             'total_tokens': tokens}
    if cost_micros is not None:
        usage['cost_micros'] = cost_micros
    response = {'id': 'resp_a519_fake', 'model': 'fake-injected-model',
                'output': output, 'usage': usage}
    if status is not None:
        response['status'] = status
    return response


class DeterministicIds:
    def __init__(self):
        self.counts = {}

    def __call__(self, prefix):
        count = self.counts.get(prefix, 0) + 1
        self.counts[prefix] = count
        return prefix + f'{count:024x}'


def seed_facade(path):
    """Seed only synthetic signal-watcher rows for tenant A (1) and B (2)."""
    clock = FixedClock(BASE)
    with signals.PilotSignalWatcherRegistry(path, now=clock) as store:
        first_a = store.ingest_deterministic(
            TENANT_A, 'main_roads_wa_closure', fixture('alpha'),
            source_label='Synthetic fixture source A',
            licence_label='Synthetic fixture licence not verified',
            actor='synthetic-seed-a', at=BASE)
        store.set_state(TENANT_A, first_a['signal_id'], 'active',
                        actor='synthetic-seed-a',
                        at=BASE + timedelta(minutes=1))
        for prefix, minute in (('bravo-one', 0), ('bravo-two', 2)):
            store.ingest_deterministic(
                TENANT_B, 'main_roads_wa_closure', fixture(prefix),
                source_label='Synthetic fixture source B',
                licence_label='Synthetic fixture licence not verified',
                actor='synthetic-seed-b', at=BASE + timedelta(minutes=minute))


def db_snapshot(path):
    conn = sqlite3.connect(path)
    try:
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        snapshot = {}
        for table in tables:
            rows = conn.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
            snapshot[table] = [tuple(row) for row in rows]
        return snapshot
    finally:
        conn.close()


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class RuntimeFacadeIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.facade_path = Path(cls.temp.name) / 'facade.sqlite3'
        seed_facade(cls.facade_path)
        cls.facade = facade.PilotAgentFacade(
            cls.facade_path, now=FixedClock(FACADE_NOW))
        cls.before_db = db_snapshot(cls.facade_path)
        cls.before_hash = file_sha256(cls.facade_path)

    @classmethod
    def tearDownClass(cls):
        cls.facade.close()
        cls.temp.cleanup()

    def assert_facade_unmutated(self):
        self.assertEqual(db_snapshot(self.facade_path), self.before_db)
        self.assertEqual(file_sha256(self.facade_path), self.before_hash)

    def make_runtime(self, registry):
        # In-memory audit ledger keeps the focused gate fast; redaction is
        # checked through every returned event/prompt/DB-bound payload here.
        runtime = PilotAgentRuntime(
            registry=registry, audit_path=':memory:',
            now=FixedClock(FACADE_NOW), id_generator=DeterministicIds())
        self.addCleanup(runtime.close)
        return runtime

    def facade_registry(self, dispatch_spy=None):
        summary_calls = []

        def safe_summary(args, context):
            summary_calls.append(copy.deepcopy(args))
            agent_name = args.get('agent_name') or 'signal_watcher'
            return self.facade.summarize_agent(
                TENANT_A, agent_name, principal_tenant=TENANT_A,
                at=FACADE_NOW)

        def cross_summary(args, context):
            # Caller-supplied principal is TENANT_A; facade must deny B.
            return self.facade.tenant_summary(
                args.get('tenant_id'), principal_tenant=TENANT_A,
                at=FACADE_NOW)

        def dispatch_handler(args, context):
            if dispatch_spy is not None:
                dispatch_spy.append(copy.deepcopy(args))
            raise AssertionError('Approval-gated handler must never execute')

        registry = ToolRegistry(
            ['facade.summary', 'facade.summary_for', 'dispatch.request'],
            [
                ToolSpec('facade.summary',
                         'Read-only tenant-scoped facade summary for the authenticated tenant.',
                         safe_summary, ('agent_name',), 'read_only'),
                ToolSpec('facade.summary_for',
                         'Read-only facade summary request constrained by the caller principal.',
                         cross_summary, ('tenant_id',), 'read_only'),
                ToolSpec('dispatch.request',
                         'Consequential dispatch request; requires human approval and never executes here.',
                         dispatch_handler, ('note',), 'consequential', True),
            ])
        return registry, summary_calls

    def test_allowlisted_read_only_tool_returns_tenant_scoped_summary_and_redacts_audit(self):
        registry, summary_calls = self.facade_registry()
        runtime = self.make_runtime(registry)
        objective = (
            f'Prepare a draft tenant summary; token={SECRET}; '
            f'contact {EMAIL} or {PHONE}.')
        context = {'signals': [{'label': 'synthetic-caller-input'}],
                   'brief_sections': [{'title': 'Synthetic', 'body': 'draft'}]}
        transport = FakeTransport([
            fake_response(calls=[('facade.summary', {})]),
            fake_response(text='Draft summary for human review; no external action was taken.'),
        ])
        result = runtime.run(
            objective, context=context,
            budget=RunBudget(max_tokens=32000, max_model_requests=3,
                             max_tool_calls=3),
            transport=transport, tool_names=['facade.summary', 'dispatch.request'])
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['execution_mode'], 'llm')
        self.assertEqual(result['external_actions'], 'none')
        self.assertEqual(len(summary_calls), 1)
        summary = result['tool_outputs']['facade.summary']
        self.assertEqual(summary['agent'], 'signal_watcher')
        self.assertEqual(summary['module'],
                         'corridor_lifeline.pilot_signal_watcher')
        self.assertTrue(summary['read_only'])
        self.assertEqual(summary['counts']['signals_total'], 1)
        self.assertTrue(summary['labels']['caller_supplied_labels_only'])
        self.assertFalse(summary['labels']['licence_verified'])
        self.assertEqual(summary['labels']['external_calls'], 0)
        # Tenant B has two signals; tenant-scoped A summary never reports them.
        summary_a = self.facade.tenant_summary(
            TENANT_A, principal_tenant=TENANT_A, at=FACADE_NOW)
        summary_b = self.facade.tenant_summary(
            TENANT_B, principal_tenant=TENANT_B, at=FACADE_NOW)
        self.assertEqual(summary_a['agents']['signal_watcher']['counts']['signals_total'], 1)
        self.assertEqual(summary_a['aggregate']['total_tracked_records'], 1)
        self.assertEqual(summary_b['agents']['signal_watcher']['counts']['signals_total'], 2)
        self.assertEqual(summary_b['aggregate']['total_tracked_records'], 2)
        raw_json = json.dumps(result) + json.dumps(transport.calls)
        self.assertNotIn(TENANT_B, raw_json)
        self.assertNotIn('bravo-one', raw_json)
        # Secret/PII redaction across prompts, result and audit events.
        events = runtime.list_events(result['run_id'])
        for sentinel in (SECRET, EMAIL, PHONE):
            self.assertNotIn(sentinel, json.dumps(transport.calls))
            self.assertNotIn(sentinel, json.dumps(result))
            self.assertNotIn(sentinel, json.dumps(events))
        self.assertIn('[REDACTED', json.dumps(events))
        self.assertEqual(events[0]['kind'], 'run_started')
        self.assertIn('facade.summary', [e['payload'].get('tool')
                                         for e in events
                                         if e['kind'] == 'tool_result'])
        self.assertTrue(any(e['kind'] == 'prompt' for e in events))
        self.assertEqual(events[-1]['kind'], 'run_completed')
        # Non-allowlisted tool cannot be registered or selected.
        with self.assertRaises(ToolRegistryError):
            registry.register(ToolSpec(
                'evil.tool', 'Not in allowlist.', lambda a, c: {}))
        with self.assertRaises(ToolValidationError) as ctx:
            runtime.run('Synthetic', tool_names=['evil.tool'])
        self.assertEqual(str(ctx.exception), 'Tool is not allowlisted')
        self.assert_facade_unmutated()

    def test_cross_tenant_and_non_allowlisted_tool_denied_fixed_secret_free(self):
        registry, summary_calls = self.facade_registry()
        runtime = self.make_runtime(registry)
        # Direct facade cross-tenant boundary is fixed generic 404, no echo.
        with self.assertRaises(facade.AgentFacadeNotFoundError) as ctx:
            self.facade.tenant_summary(
                TENANT_B, principal_tenant=TENANT_A, at=FACADE_NOW)
        self.assertEqual(str(ctx.exception), 'Tenant agent summary not found')
        self.assertEqual(ctx.exception.status, 404)
        self.assertNotIn(TENANT_B, str(ctx.exception))
        with self.assertRaises(facade.AgentFacadeSecretError):
            self.facade.tenant_summary(
                'token=' + SECRET, principal_tenant=TENANT_A,
                at=FACADE_NOW)
        # Runtime tool path: model asks for cross-tenant summary and non-allowlisted tool.
        transport = FakeTransport([
            fake_response(calls=[
                ('facade.summary_for', {'tenant_id': TENANT_B}),
                ('evil.tool', {'token': AUTH_SECRET}),
                ('facade.summary', {'tenant_id': TENANT_B}),
            ]),
            fake_response(text='Draft summary for human review; no external action was taken.'),
        ])
        result = runtime.run(
            'Attempt synthetic cross-tenant and non-allowlisted tool calls.',
            context={}, budget=RunBudget(max_tokens=32000, max_model_requests=3,
                                         max_tool_calls=4),
            transport=transport,
            tool_names=['facade.summary', 'facade.summary_for', 'dispatch.request'])
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['execution_mode'], 'llm')
        self.assertEqual(summary_calls, [])
        self.assertEqual(result['tool_outputs'], {})
        raw = json.dumps(result) + json.dumps(transport.calls)
        self.assertNotIn(AUTH_SECRET, raw)
        self.assertNotIn('RAW-BRAVO', raw)
        self.assertNotIn('signals_total', json.dumps(result['tool_outputs']))
        self.assertNotIn('facade-summary', raw)
        events = runtime.list_events(result['run_id'])
        errors = [e for e in events if e['kind'] == 'tool_error']
        blocked = [e for e in events if e['kind'] == 'tool_blocked']
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]['payload']['message'],
                         'Tool execution failed; no result confirmed.')
        self.assertNotIn(TENANT_B, json.dumps(errors))
        self.assertGreaterEqual(len(blocked), 2)
        self.assertTrue(all(e['payload']['reason'] == 'tool_validation_failed'
                            for e in blocked))
        self.assertTrue(all(e['payload']['message'] ==
                            'Tool call was rejected by allowlist or argument validation; no tool ran.'
                            for e in blocked))
        self.assertFalse(any(e['kind'] == 'tool_result' for e in events))
        self.assert_facade_unmutated()

    def test_approval_gated_action_does_not_execute_without_approval(self):
        dispatch_spy = []
        registry, summary_calls = self.facade_registry(dispatch_spy)
        runtime = self.make_runtime(registry)
        transport = FakeTransport([
            fake_response(calls=[('dispatch.request',
                                  {'note': 'synthetic dispatch request'})]),
        ])
        result = runtime.run(
            'Prepare a synthetic dispatch request for human approval.',
            context={}, transport=transport,
            tool_names=['facade.summary', 'dispatch.request'])
        self.assertEqual(result['status'], 'awaiting_approval')
        self.assertEqual(result['execution_mode'], 'approval_gate')
        self.assertEqual(dispatch_spy, [])
        self.assertEqual(summary_calls, [])
        self.assertEqual(result['external_actions'], 'none')
        self.assertFalse(result['executed_external_action'])
        self.assertEqual(result['approval']['status'], 'pending')
        self.assertEqual(result['approval']['tool'], 'dispatch.request')
        self.assertFalse(result['approval']['executed'])
        self.assertEqual(result['approval']['external_execution'], 'none')
        self.assertEqual(result['tool_outputs'], {})
        events = runtime.list_events(result['run_id'])
        self.assertNotIn('tool_result', [e['kind'] for e in events])
        self.assertIn('approval_requested', [e['kind'] for e in events])
        approval_id = result['approval']['approval_id']
        # Still pending without decision; handler still untouched.
        self.assertEqual(runtime.get_approval(approval_id)['status'], 'pending')
        self.assertEqual(dispatch_spy, [])
        self.assert_facade_unmutated()
        # Human rejection is immutable, redacted and still never executes.
        rejected = runtime.decide_approval(
            result['run_id'], approval_id, 'rejected',
            f'reviewer {EMAIL}',
            f'Synthetic rejection reason token={APPROVAL_SECRET} phone {PHONE}')
        self.assertEqual(rejected['status'], 'rejected')
        self.assertEqual(rejected['approval']['status'], 'rejected')
        self.assertFalse(rejected['approval']['executed'])
        self.assertEqual(rejected['approval']['external_execution'], 'none')
        self.assertIn('[REDACTED_EMAIL]', rejected['approval']['decided_by'])
        self.assertIn('[REDACTED]', rejected['approval']['decision_reason'])
        self.assertNotIn(APPROVAL_SECRET, json.dumps(rejected))
        self.assertNotIn(EMAIL, json.dumps(rejected))
        self.assertNotIn(PHONE, json.dumps(rejected))
        self.assertEqual(dispatch_spy, [])
        with self.assertRaises(ApprovalError) as ctx:
            runtime.decide_approval(result['run_id'], approval_id, 'approved',
                                    'human.reviewer', 'Second decision')
        self.assertEqual(str(ctx.exception), 'Approval decision is final')
        # Even explicit human approval leaves external execution to the human.
        transport2 = FakeTransport([
            fake_response(calls=[('dispatch.request',
                                  {'note': 'second synthetic dispatch request'})]),
        ])
        approved_run = runtime.run(
            'Prepare a second synthetic dispatch request for human approval.',
            context={}, transport=transport2,
            tool_names=['facade.summary', 'dispatch.request'])
        approved = runtime.decide_approval(
            approved_run['run_id'],
            approved_run['approval']['approval_id'], 'approved',
            'human.reviewer', 'Synthetic approval reason')
        self.assertEqual(approved['status'], 'approved_for_human_action')
        self.assertEqual(approved['approval']['status'], 'approved')
        self.assertFalse(approved['approval']['executed'])
        self.assertEqual(approved['approval']['external_execution'], 'none')
        self.assertEqual(approved['external_actions'], 'none')
        self.assertFalse(approved['executed_external_action'])
        self.assertIn('no dispatch, spend, lodgement', approved['handoff'])
        self.assertEqual(dispatch_spy, [])
        self.assert_facade_unmutated()

    def test_budget_exhaustion_falls_back_deterministically_without_state_mutation(self):
        registry, summary_calls = self.facade_registry()
        runtime = self.make_runtime(registry)
        # Preflight exhaustion: no model request is made.
        transport = FakeTransport([fake_response(
            text='Draft summary for human review; no external action was taken.')])
        result = runtime.run(
            'Synthetic budget exhaustion summary request.', context={
                'signals': [{'label': 'caller-supplied'}],
                'brief_sections': [{'title': 'Synthetic', 'body': 'draft'}]},
            budget=RunBudget(max_tokens=100, max_model_requests=3,
                             max_tool_calls=4),
            transport=transport, tool_names=['facade.summary', 'dispatch.request'])
        self.assertEqual(len(transport.calls), 0)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['execution_mode'], 'deterministic_fallback')
        self.assertEqual(result['fallback_reason'], 'token_budget_exhausted')
        self.assertEqual(result['receipts'], [])
        self.assertEqual(result['external_actions'], 'none')
        self.assertIn('facade.summary', result['tool_outputs'])
        summary = result['tool_outputs']['facade.summary']
        self.assertEqual(summary['agent'], 'signal_watcher')
        self.assertEqual(summary['counts']['signals_total'], 1)
        self.assertEqual(result['budget_accounting']['tokens_used'], 0)
        # Provider-reported overrun retains receipt and stops further calls.
        transport = FakeTransport([
            fake_response(calls=[('facade.summary', {})], tokens=25000),
            fake_response(text='Second response must not be requested.'),
        ])
        overrun = runtime.run(
            'Synthetic token overrun summary request.', context={},
            budget=RunBudget(max_tokens=20000, max_model_requests=3,
                             max_tool_calls=4),
            transport=transport,
            tool_names=['facade.summary', 'dispatch.request'])
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(len(overrun['receipts']), 1)
        self.assertEqual(overrun['execution_mode'], 'deterministic_fallback')
        self.assertEqual(overrun['fallback_reason'], 'token_budget_exceeded')
        self.assertEqual(overrun['budget_accounting']['tokens_used'], 25000)
        self.assertEqual(overrun['tool_outputs']['facade.summary'], summary)
        self.assertEqual(overrun['narrative'], result['narrative'])
        self.assertEqual(overrun['external_actions'], 'none')
        # Repeating the exhausted preflight is deterministic (same tool output/narrative).
        transport_repeat = FakeTransport([fake_response(text='unused')])
        repeat = runtime.run(
            'Synthetic budget exhaustion summary request.', context={
                'signals': [{'label': 'caller-supplied'}],
                'brief_sections': [{'title': 'Synthetic', 'body': 'draft'}]},
            budget=RunBudget(max_tokens=100, max_model_requests=3,
                             max_tool_calls=4),
            transport=transport_repeat,
            tool_names=['facade.summary', 'dispatch.request'])
        self.assertEqual(repeat['execution_mode'], 'deterministic_fallback')
        self.assertEqual(repeat['fallback_reason'], 'token_budget_exhausted')
        self.assertEqual(repeat['tool_outputs'], result['tool_outputs'])
        self.assertEqual(repeat['narrative'], result['narrative'])
        self.assert_facade_unmutated()


if __name__ == '__main__':
    unittest.main()
