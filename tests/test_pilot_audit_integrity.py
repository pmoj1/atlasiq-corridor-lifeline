"""A331 deterministic synthetic tests for tenant-scoped audit integrity.

Pure synthetic records/temp fixtures only; no real data, secrets, network,
provider or deployment calls. Covers deterministic per-tenant hash-chain
construction with injected clocks, verification with tamper/gap/sequence
detection, strict cross-tenant chain rejection/isolation, detail sanitisation
and strict input validation that never echoes secret-like values, exact safe
verdict shape, aliases, and absence of external-call imports.
"""
import ast
import copy
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest

from corridor_lifeline import pilot_audit_integrity as integrity
from corridor_lifeline.tenant_auth import AUDIT_GENESIS, audit_entry_hash

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_synthetic_alpha_a331'
TENANT_B = 'ten_synthetic_beta_a331'
SECRET_MARKER = 'SYNTHETIC-A331-SECRET-MARKER-9f3a'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER


class FakeClock:
    def __init__(self, values):
        self.values = list(values)
        self.calls = 0

    def __call__(self):
        value = self.values[min(self.calls, len(self.values) - 1)]
        self.calls += 1
        return value


def record(index=1, **overrides):
    value = {
        'at': (BASE + timedelta(seconds=index)).astimezone(timezone.utc).isoformat(),
        'actor': f'synthetic-operator-{index}@example.invalid',
        'action': 'reading_manual',
        'entity_id': f'entity-{index}',
        'detail': {'reading_id': f'rd_synthetic_a331_{index}', 'count': index},
    }
    value.update(overrides)
    return value


class ChainConstructionTests(unittest.TestCase):
    def test_build_verify_determinism_injected_clock_and_hash_interop(self):
        records = [record(1), record(2), record(3)]
        original = copy.deepcopy(records)
        chain = integrity.build_tenant_audit_chain(TENANT_A, records)
        self.assertEqual(records, original)
        self.assertEqual(len(chain), 3)
        self.assertEqual([item['sequence'] for item in chain], [1, 2, 3])
        self.assertEqual([item['tenant_id'] for item in chain], [TENANT_A] * 3)
        self.assertEqual(chain[0]['prev_hash'], AUDIT_GENESIS)
        self.assertEqual(chain[0]['prev_hash'], integrity.GENESIS_HASH)
        # Output detail is canonical JSON text and hashes match the existing
        # shared audit_entry_hash primitive exactly.
        expected_detail = json.dumps(
            records[0]['detail'], sort_keys=True, ensure_ascii=True,
            separators=(',', ':'))
        self.assertEqual(chain[0]['detail'], expected_detail)
        expected_hash = audit_entry_hash(
            AUDIT_GENESIS,
            [1, TENANT_A, chain[0]['at'], chain[0]['actor'],
             'reading_manual', 'entity-1', expected_detail])
        self.assertEqual(chain[0]['entry_hash'], expected_hash)
        self.assertEqual(chain[1]['prev_hash'], chain[0]['entry_hash'])
        self.assertEqual(chain[2]['prev_hash'], chain[1]['entry_hash'])
        verdict = integrity.verify_tenant_audit_chain(TENANT_A, chain)
        self.assertEqual(verdict, {
            'ok': True, 'checked': 3, 'broken_at': None, 'reason': None})
        self.assertEqual(set(verdict), {'ok', 'checked', 'broken_at', 'reason'})
        # Repeated build and canonical input-key ordering are deterministic.
        self.assertEqual(integrity.build_tenant_audit_chain(TENANT_A, records),
                         chain)
        reordered_keys = [
            {'detail': {'count': 1, 'reading_id': 'rd_synthetic_a331_1'},
             'entity_id': 'entity-1', 'action': 'reading_manual',
             'actor': 'synthetic-operator-1@example.invalid',
             'at': records[0]['at']},
            record(2), record(3),
        ]
        self.assertEqual(
            integrity.build_tenant_audit_chain(TENANT_A, reordered_keys), chain)

        # Injected clock supplies missing at values deterministically; explicit
        # at values do not call the clock.
        clock = FakeClock([
            BASE + timedelta(seconds=10),
            (BASE + timedelta(seconds=20)).timestamp(),
            (BASE + timedelta(seconds=30)).astimezone(
                timezone(timedelta(hours=8))).isoformat(),
        ])
        no_times = [
            {'actor': 'a', 'action': 'login_succeeded', 'detail': {'n': 1}},
            {'actor': 'b', 'action': 'data_import', 'detail': {'n': 2}},
            {'actor': 'c', 'action': 'data_export', 'detail': {'n': 3}},
        ]
        clock_chain = integrity.build_tenant_audit_chain(
            TENANT_A, no_times, clock=clock)
        self.assertEqual(clock.calls, 3)
        self.assertEqual(clock_chain[0]['at'],
                         '2026-12-21T00:00:10.000000+00:00')
        self.assertEqual(clock_chain[1]['at'],
                         '2026-12-21T00:00:20.000000+00:00')
        self.assertEqual(clock_chain[2]['at'],
                         '2026-12-21T00:00:30.000000+00:00')
        self.assertEqual(
            integrity.build_tenant_audit_chain(TENANT_A, no_times,
                                               clock=FakeClock([
                                                   BASE + timedelta(seconds=10),
                                                   BASE + timedelta(seconds=20),
                                                   BASE + timedelta(seconds=30),
                                               ])),
            clock_chain)
        not_called = FakeClock([BASE])
        explicit = integrity.build_tenant_audit_chain(
            TENANT_A, [record(1, at=BASE.isoformat())], clock=not_called)
        self.assertEqual(not_called.calls, 0)
        self.assertEqual(explicit[0]['at'], '2026-12-21T00:00:00.000000+00:00')
        self.assertEqual(clock_chain[0]['entity_id'], None)
        self.assertEqual(json.loads(clock_chain[0]['detail']), {'n': 1})

        # Non-default start sequence builds/verifies contiguous chain from it.
        start_chain = integrity.build_tenant_audit_chain(
            TENANT_A, [record(1), record(2)], start_sequence=5)
        self.assertEqual([item['sequence'] for item in start_chain], [5, 6])
        self.assertEqual(start_chain[0]['prev_hash'], AUDIT_GENESIS)
        self.assertEqual(
            integrity.verify_tenant_audit_chain(
                TENANT_A, start_chain, expected_start_sequence=5),
            {'ok': True, 'checked': 2, 'broken_at': None, 'reason': None})
        # Empty chain verifies cleanly.
        self.assertEqual(integrity.verify_tenant_audit_chain(TENANT_A, []),
                         {'ok': True, 'checked': 0, 'broken_at': None,
                          'reason': None})
        # Aliases/public constants are present.
        self.assertIs(integrity.build_audit_chain,
                      integrity.build_tenant_audit_chain)
        self.assertIs(integrity.verify_audit_chain,
                      integrity.verify_tenant_audit_chain)
        for name in ('build_tenant_audit_chain', 'verify_tenant_audit_chain',
                     'AuditIntegrityError', 'AuditIntegrityValidationError',
                     'AuditIntegrityScopeError', 'CHAIN_FORMAT',
                     'CHAIN_VERSION', 'GENESIS_HASH', 'FAILURE_REASONS'):
            self.assertIn(name, integrity.__all__)
        self.assertEqual(integrity.GENESIS_HASH, AUDIT_GENESIS)
        self.assertEqual(integrity.CHAIN_FORMAT,
                         'atlasiq-pilot-audit-chain')


class TamperGapSequenceIsolationTests(unittest.TestCase):
    def make_chain(self, tenant=TENANT_A, count=4):
        return integrity.build_tenant_audit_chain(
            tenant, [record(index) for index in range(1, count + 1)])

    def assert_safe_failure(self, result, *, checked, broken_at, reason):
        self.assertEqual(result, {
            'ok': False, 'checked': checked, 'broken_at': broken_at,
            'reason': reason})
        self.assertIs(type(result['ok']), bool)
        self.assertIs(type(result['checked']), int)
        self.assertIs(type(result['broken_at']), int)
        self.assertIn(result['reason'], integrity.FAILURE_REASONS)
        self.assertNotIn(SECRET_MARKER, json.dumps(result))

    def test_tamper_detection_content_prev_and_entry_hash_mutations(self):
        chain = self.make_chain()
        intact = integrity.verify_tenant_audit_chain(TENANT_A, chain)
        self.assertTrue(intact['ok'])

        # Detail/actor/at content mutation -> entry_hash_mismatch at row 2.
        for field, value in (
                ('detail', json.dumps({'tampered': 'x'})),
                ('actor', 'tampered-actor'),
                ('at', '2026-12-21T09:00:00.000000+00:00'),
                ('action', 'tampered_action')):
            with self.subTest(field=field):
                mutated = copy.deepcopy(chain)
                mutated[1][field] = value
                result = integrity.verify_tenant_audit_chain(TENANT_A, mutated)
                self.assert_safe_failure(
                    result, checked=1, broken_at=2,
                    reason='entry_hash_mismatch')

        # Valid-format prev_hash mutation -> prev_hash_mismatch.
        mutated_prev = copy.deepcopy(chain)
        mutated_prev[2]['prev_hash'] = 'f' * 64
        self.assert_safe_failure(
            integrity.verify_tenant_audit_chain(TENANT_A, mutated_prev),
            checked=2, broken_at=3, reason='prev_hash_mismatch')

        # Valid-format entry_hash mutation -> entry_hash_mismatch.
        mutated_entry = copy.deepcopy(chain)
        mutated_entry[3]['entry_hash'] = 'e' * 64
        self.assert_safe_failure(
            integrity.verify_tenant_audit_chain(TENANT_A, mutated_entry),
            checked=3, broken_at=4, reason='entry_hash_mismatch')

        # Secret-looking tampered detail never appears in the safe verdict.
        secret_tamper = copy.deepcopy(chain)
        secret_tamper[1]['detail'] = json.dumps(
            {'note': SECRET_ASSIGNMENT, 'password': SECRET_MARKER})
        result = integrity.verify_tenant_audit_chain(TENANT_A, secret_tamper)
        self.assertEqual(result['reason'], 'entry_hash_mismatch')
        self.assertNotIn(SECRET_MARKER, json.dumps(result))
        self.assertEqual(secret_tamper[1]['detail'],
                         json.dumps({'note': SECRET_ASSIGNMENT,
                                     'password': SECRET_MARKER}))

    def test_gap_sequence_order_duplicate_and_deletion_detection(self):
        chain = self.make_chain(count=4)

        # Deleting a middle row leaves a sequence gap.
        missing_middle = [chain[0], chain[1], chain[3]]
        self.assert_safe_failure(
            integrity.verify_tenant_audit_chain(TENANT_A, missing_middle),
            checked=2, broken_at=4, reason='sequence_gap')
        # Deleting the first row is a gap at sequence 2.
        missing_first = chain[1:]
        self.assert_safe_failure(
            integrity.verify_tenant_audit_chain(TENANT_A, missing_first),
            checked=0, broken_at=2, reason='sequence_gap')
        # A future gap with no hash repair still reports the sequence gap.
        gap_record = copy.deepcopy(chain[2])
        gap_record['sequence'] = 9
        self.assert_safe_failure(
            integrity.verify_tenant_audit_chain(
                TENANT_A, [chain[0], chain[1], gap_record]),
            checked=2, broken_at=9, reason='sequence_gap')
        # Duplicate sequence is distinguished from a missing gap.
        duplicate = [chain[0], copy.deepcopy(chain[0]), chain[1]]
        self.assert_safe_failure(
            integrity.verify_tenant_audit_chain(TENANT_A, duplicate),
            checked=1, broken_at=1, reason='duplicate_sequence')
        # A lower sequence than expected start is sequence_order.
        self.assert_safe_failure(
            integrity.verify_tenant_audit_chain(
                TENANT_A, [chain[0]], expected_start_sequence=2),
            checked=0, broken_at=1, reason='sequence_order')
        # Truncating the tail without an external anchor leaves a valid prefix
        # (documented local-chain limit); the verdict reflects only checked rows.
        self.assertEqual(
            integrity.verify_tenant_audit_chain(TENANT_A, chain[:-1]),
            {'ok': True, 'checked': 3, 'broken_at': None, 'reason': None})

    def test_strict_tenant_isolation_cross_tenant_chain_never_verifies(self):
        chain_a = self.make_chain(TENANT_A, count=3)
        chain_b = self.make_chain(TENANT_B, count=3)
        # Chain B never verifies as tenant A and vice versa.
        self.assert_safe_failure(
            integrity.verify_tenant_audit_chain(TENANT_A, chain_b),
            checked=0, broken_at=1, reason='tenant_mismatch')
        self.assert_safe_failure(
            integrity.verify_tenant_audit_chain(TENANT_B, chain_a),
            checked=0, broken_at=1, reason='tenant_mismatch')
        # Splicing a valid foreign record into own chain stops at the foreign
        # row and never reports ok.
        spliced = [chain_a[0], chain_b[2], chain_a[1]]
        self.assert_safe_failure(
            integrity.verify_tenant_audit_chain(TENANT_A, spliced),
            checked=1, broken_at=3, reason='tenant_mismatch')
        # Even a relinked mixed-tenant hash pair is rejected by tenant scope.
        mixed = copy.deepcopy(chain_a[0])
        mixed['sequence'] = 2
        mixed['prev_hash'] = chain_a[0]['entry_hash']
        mixed['tenant_id'] = TENANT_B
        mixed['entry_hash'] = audit_entry_hash(
            chain_a[0]['entry_hash'],
            [2, TENANT_B, mixed['at'], mixed['actor'], mixed['action'],
             mixed['entity_id'], mixed['detail']])
        self.assert_safe_failure(
            integrity.verify_tenant_audit_chain(
                TENANT_A, [chain_a[0], mixed]),
            checked=1, broken_at=2, reason='tenant_mismatch')
        # Builder refuses a foreign-tenant-tagged record before constructing.
        with self.assertRaises(integrity.AuditIntegrityScopeError):
            integrity.build_tenant_audit_chain(
                TENANT_A, [record(1, tenant_id=TENANT_B)])
        built_a = integrity.build_tenant_audit_chain(
            TENANT_A, [record(1, tenant_id=TENANT_A)])
        self.assertEqual(built_a[0]['tenant_id'], TENANT_A)


class ValidationAndSecretSafetyTests(unittest.TestCase):
    def test_invalid_inputs_raise_clear_static_errors_no_secret_echo(self):
        valid = [record(1)]
        for tenant in (None, '', ' ten', 'ten ', 'te n', 'te\x00n', 't' * 201,
                       7, True, ['ten']):
            for call in (
                    lambda t=tenant: integrity.build_tenant_audit_chain(
                        t, valid),
                    lambda t=tenant: integrity.verify_tenant_audit_chain(
                        t, [])):
                with self.assertRaises(
                        integrity.AuditIntegrityValidationError):
                    call()
        for start in (0, -1, True, 1.5, '1', None):
            with self.assertRaises(integrity.AuditIntegrityValidationError):
                integrity.build_tenant_audit_chain(
                    TENANT_A, valid, start_sequence=start)
            with self.assertRaises(integrity.AuditIntegrityValidationError):
                integrity.verify_tenant_audit_chain(
                    TENANT_A, [], expected_start_sequence=start)
        for max_records in (0, -1, True, 1.5, '1', None):
            with self.assertRaises(integrity.AuditIntegrityValidationError):
                integrity.build_tenant_audit_chain(
                    TENANT_A, valid, max_records=max_records)
            with self.assertRaises(integrity.AuditIntegrityValidationError):
                integrity.verify_tenant_audit_chain(
                    TENANT_A, [], max_records=max_records)
        with self.assertRaises(integrity.AuditIntegrityValidationError):
            integrity.build_tenant_audit_chain(
                TENANT_A, valid, max_records=integrity.MAX_RECORDS + 1)
        for bad_records in ('text', b'bytes', 42, [None], [['bad']]):
            with self.assertRaises(integrity.AuditIntegrityValidationError):
                integrity.build_tenant_audit_chain(TENANT_A, bad_records)
        # Max-record cap rejects oversized collection without partially building.
        with self.assertRaises(integrity.AuditIntegrityValidationError):
            integrity.build_tenant_audit_chain(
                TENANT_A, [record(1), record(2)], max_records=1)

        # Build-time field validation.
        bad_build_records = [
            record(1, unknown='x'),
            {'action': 'reading_manual'},
            record(1, actor=''),
            record(1, actor=' a'),
            record(1, actor='a\x00b'),
            record(1, actor='a' * 255),
            record(1, action='Bad Action'),
            record(1, action='a' * 65),
            record(1, entity_id=' a'),
            record(1, entity_id='e' * 201),
            record(1, detail={'x': float('nan')}),
            record(1, detail={'x': float('inf')}),
            record(1, detail={'x': 1 << 1025}),
            record(1, detail={str(i): i for i in range(101)}),
            record(1, detail=list(range(201))),
            record(1, detail='x' * 4097),
            record(1, at='not-a-timestamp'),
            record(1, at=datetime(2026, 12, 21, 0, 0)),
            record(1, at=True),
            record(1, sequence=2),
            record(1, tenant_id='bad tenant'),
        ]
        for item in bad_build_records:
            with self.subTest(item=repr(item)[:50]):
                with self.assertRaises(integrity.AuditIntegrityError):
                    integrity.build_tenant_audit_chain(TENANT_A, [item])
        # Nested detail depth cap and key validation.
        deep = {}
        cursor = deep
        for _ in range(8):
            cursor['next'] = {}
            cursor = cursor['next']
        with self.assertRaises(integrity.AuditIntegrityValidationError):
            integrity.build_tenant_audit_chain(
                TENANT_A, [record(1, detail=deep)])
        for bad_detail in ({1: 'x'}, {'bad\x00key': 'x'}, {'k' * 101: 'x'},
                           object()):
            with self.assertRaises(integrity.AuditIntegrityValidationError):
                integrity.build_tenant_audit_chain(
                    TENANT_A, [record(1, detail=bad_detail)])

        # Verify-time structural validation before any hash comparison.
        chain = integrity.build_tenant_audit_chain(TENANT_A, valid)
        bad_verify = []
        missing = copy.deepcopy(chain[0])
        missing.pop('entry_hash')
        bad_verify.append(missing)
        extra = copy.deepcopy(chain[0])
        extra['unknown'] = 'x'
        bad_verify.append(extra)
        for bad in (
                {**chain[0], 'sequence': 0},
                {**chain[0], 'sequence': True},
                {**chain[0], 'tenant_id': ' bad'},
                {**chain[0], 'at': 'bad'},
                {**chain[0], 'actor': 'bad\x00actor'},
                {**chain[0], 'action': 'BAD'},
                {**chain[0], 'prev_hash': 'not-a-hash'},
                {**chain[0], 'entry_hash': 'A' * 64},
                {**chain[0], 'detail': {'x': float('nan')}}):
            bad_verify.append(bad)
        for bad in bad_verify:
            with self.assertRaises(integrity.AuditIntegrityError):
                integrity.verify_tenant_audit_chain(TENANT_A, [bad])

        # Clock validation is static and never echoes exception text.
        with self.assertRaises(integrity.AuditIntegrityValidationError):
            integrity.build_tenant_audit_chain(
                TENANT_A, [record(1, at=None)], clock='not-callable')
        with self.assertRaises(integrity.AuditIntegrityValidationError):
            integrity.build_tenant_audit_chain(
                TENANT_A, [record(1, at=None)], clock=lambda: datetime(2026, 12, 21))
        with self.assertRaises(integrity.AuditIntegrityValidationError):
            integrity.build_tenant_audit_chain(
                TENANT_A, [record(1, at=None)], clock=lambda: float('nan'))
        with self.assertRaises(integrity.AuditIntegrityValidationError) as caught:
            integrity.build_tenant_audit_chain(
                TENANT_A, [record(1, at=None)],
                clock=lambda: (_ for _ in ()).throw(
                    RuntimeError(SECRET_MARKER)))
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Secret-like invalid values are not echoed in errors.
        secret_cases = [
            lambda: integrity.build_tenant_audit_chain(
                ' ' + SECRET_MARKER + ' ', valid),
            lambda: integrity.build_tenant_audit_chain(
                TENANT_A, [record(1, actor=SECRET_ASSIGNMENT)]),
            lambda: integrity.build_tenant_audit_chain(
                TENANT_A, [record(1, entity_id=SECRET_ASSIGNMENT)]),
            lambda: integrity.build_tenant_audit_chain(
                TENANT_A, [record(1, action=SECRET_MARKER)]),
            lambda: integrity.build_tenant_audit_chain(
                TENANT_A, [record(1, at=SECRET_MARKER)]),
            lambda: integrity.verify_tenant_audit_chain(
                TENANT_A, [{**chain[0], 'entry_hash': SECRET_MARKER}]),
        ]
        for call in secret_cases:
            with self.assertRaises(integrity.AuditIntegrityError) as caught:
                call()
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_detail_sanitisation_redacts_sensitive_keys_and_secret_text(self):
        records = [
            record(1, detail={
                'password': SECRET_MARKER,
                'api_key': 'sk-' + SECRET_MARKER,
                'note': SECRET_ASSIGNMENT,
                'nested': {'token': SECRET_MARKER, 'safe': 'visible'},
                'list': [SECRET_ASSIGNMENT, 'visible'],
                'cookie_value': 'atlasiq_pilot_session=' + SECRET_MARKER,
            }),
            record(2, detail=json.dumps({
                'secret': SECRET_MARKER, 'safe': 2})),
        ]
        chain = integrity.build_tenant_audit_chain(TENANT_A, records)
        detail_one = json.loads(chain[0]['detail'])
        self.assertEqual(detail_one['password'], integrity.REDACTED)
        self.assertEqual(detail_one['api_key'], integrity.REDACTED)
        self.assertEqual(detail_one['note'], integrity.REDACTED)
        self.assertEqual(detail_one['nested']['token'], integrity.REDACTED)
        self.assertEqual(detail_one['nested']['safe'], 'visible')
        self.assertEqual(detail_one['list'][0], integrity.REDACTED)
        self.assertEqual(detail_one['list'][1], 'visible')
        # Sensitive key value and string assignment both redacted; no marker.
        for item in chain:
            self.assertNotIn(SECRET_MARKER, item['detail'])
        self.assertEqual(json.loads(chain[1]['detail']),
                         {'secret': integrity.REDACTED, 'safe': 2})
        self.assertEqual(
            integrity.verify_tenant_audit_chain(TENANT_A, chain),
            {'ok': True, 'checked': 2, 'broken_at': None, 'reason': None})

    def test_module_has_no_external_actions_and_only_stdlib_imports(self):
        path = Path(integrity.__file__)
        tree = ast.parse(path.read_text(encoding='utf-8'))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        allowed = {
            '__future__', 'collections', 'datetime', 'json', 'math', 're',
            'time', 'tenant_auth',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        self.assertEqual(integrity.FAILURE_REASONS, (
            'prev_hash_mismatch', 'entry_hash_mismatch', 'sequence_gap',
            'sequence_order', 'duplicate_sequence', 'tenant_mismatch'))


if __name__ == '__main__':
    unittest.main()
